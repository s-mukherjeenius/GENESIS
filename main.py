# GENESIS v2 — FastAPI Backend
# Full SDLC Pipeline + Sandbox Execution

import sys, io, os
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import asyncio
import json
from pathlib import Path
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import HTMLResponse, JSONResponse
import uvicorn

from core.state import PipelineState
from core.supervisor import Supervisor
from core.sandbox import Sandbox
from core.llm import get_provider_info, get_last_provider, get_call_stats, validate_providers

app = FastAPI(title="GENESIS v2", version="2.0.0")

# Validate all LLM providers at startup
validate_providers()

current_state: PipelineState = PipelineState()
active_connections: list[WebSocket] = []
is_running: bool = False

# User-input channel: supervisor sends a prompt, UI responds via /api/run/answer
_user_input_event: asyncio.Event = asyncio.Event()
_user_input_data: dict = {}

BASE_DIR = Path(__file__).parent
TEMPLATE_PATH = BASE_DIR / "ui" / "templates" / "index.html"
OUTPUT_DIR = BASE_DIR / "output"
OUTPUT_DIR.mkdir(exist_ok=True)

run_procs: dict = {}


async def broadcast(log_entry: dict):
    dead = []
    # Include live engine info with every log message
    engine = get_last_provider()
    stats = get_call_stats()
    engine_names = {"groq": "Groq/llama-3.3-70b", "gemini": "Gemini/2.5-flash", "ollama": "Ollama/local", "FAILED": "FAILED", "none": "Initializing..."}
    payload = {
        "type": "log",
        "data": log_entry,
        "engine": {
            "current": engine,
            "display": engine_names.get(engine, engine),
            "calls": stats,
        }
    }
    for ws in active_connections:
        try:
            await ws.send_text(json.dumps(payload))
        except Exception:
            dead.append(ws)
    for d in dead:
        if d in active_connections:
            active_connections.remove(d)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    active_connections.append(websocket)
    await websocket.send_text(json.dumps({"type": "state", "data": current_state.to_dict()}))
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        if websocket in active_connections:
            active_connections.remove(websocket)


@app.get("/", response_class=HTMLResponse)
async def index():
    return TEMPLATE_PATH.read_text(encoding="utf-8")


@app.get("/api/status")
async def status():
    return JSONResponse(current_state.to_dict())


@app.get("/api/llm-info")
async def llm_info():
    return JSONResponse(get_provider_info())


@app.post("/api/run")
async def run_pipeline(request: Request):
    global current_state, is_running, _user_input_event, _user_input_data
    if is_running:
        return JSONResponse({"error": "Pipeline already running"}, status_code=409)
    try:
        payload = await request.json()
    except Exception:
        payload = {}

    domain_focus = payload.get("domain_focus", "")
    custom_problem = payload.get("custom_problem", "").strip()
    is_running = True
    current_state = PipelineState()
    if custom_problem:
        current_state.custom_problem = custom_problem

    # Reset the user-input channel for this run
    _user_input_event = asyncio.Event()
    _user_input_data = {}

    async def _prompt_user_callback(prompt_payload: dict) -> dict:
        """Called by Supervisor when it needs info from the user."""
        global _user_input_event, _user_input_data
        _user_input_event.clear()
        _user_input_data = {}
        # Broadcast the prompt to all connected clients
        msg = json.dumps({"type": "user_prompt", "data": prompt_payload})
        dead = []
        for ws in active_connections:
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for d in dead:
            if d in active_connections:
                active_connections.remove(d)
        # Wait up to 5 minutes for user response
        try:
            await asyncio.wait_for(_user_input_event.wait(), timeout=300)
        except asyncio.TimeoutError:
            return {}
        return dict(_user_input_data)

    async def _run():
        global is_running
        try:
            supervisor = Supervisor(log_callback=broadcast, input_callback=_prompt_user_callback)
            await supervisor.run(current_state, domain_focus=domain_focus)
        finally:
            is_running = False
            for ws in list(active_connections):
                try:
                    await ws.send_text(json.dumps({"type": "state", "data": current_state.to_dict()}))
                except Exception:
                    pass

    asyncio.create_task(_run())
    return JSONResponse({"status": "started", "run_id": current_state.run_id})


@app.post("/api/run/answer")
async def answer_prompt(request: Request):
    """User submits answers to the pipeline's setup questions."""
    global _user_input_event, _user_input_data
    try:
        body = await request.json()
    except Exception:
        body = {}
    _user_input_data = body
    _user_input_event.set()
    return JSONResponse({"status": "received"})


@app.get("/api/output")
async def list_output():
    projects = []
    if OUTPUT_DIR.exists():
        for d in sorted(OUTPUT_DIR.iterdir(), reverse=True):
            if d.is_dir():
                manifest_path = d / "genesis_manifest.json"
                if manifest_path.exists():
                    try:
                        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                        manifest["dir"] = d.name
                        # Check if sandbox exists
                        sandbox = Sandbox(d.name)
                        manifest["sandbox_ready"] = sandbox.is_ready
                        projects.append(manifest)
                    except Exception:
                        pass
    return JSONResponse(projects)


@app.get("/api/output/{project_dir}/files")
async def list_project_files(project_dir: str):
    proj_path = OUTPUT_DIR / project_dir
    if not proj_path.exists():
        return JSONResponse({"error": "Project not found"}, status_code=404)
    files = []
    for f in proj_path.rglob("*"):
        if f.is_file() and ".git" not in str(f) and "__pycache__" not in str(f) and ".venv" not in str(f):
            rel = f.relative_to(proj_path).as_posix()
            files.append({"path": rel, "size": f.stat().st_size})
    return JSONResponse(sorted(files, key=lambda x: x["path"]))


@app.get("/api/output/{project_dir}/file")
async def read_project_file(project_dir: str, path: str):
    proj_path = OUTPUT_DIR / project_dir
    file_path = (proj_path / path).resolve()
    if not str(file_path).startswith(str(proj_path.resolve())):
        return JSONResponse({"error": "Access denied"}, status_code=403)
    if not file_path.exists():
        return JSONResponse({"error": "File not found"}, status_code=404)
    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception:
        content = "[Binary file — cannot display]"
    return JSONResponse({"path": path, "content": content})


@app.post("/api/output/{project_dir}/file")
async def save_project_file(project_dir: str, request: Request):
    proj_path = OUTPUT_DIR / project_dir
    body = await request.json()
    path = body.get("path", "")
    content = body.get("content", "")
    file_path = (proj_path / path).resolve()
    if not str(file_path).startswith(str(proj_path.resolve())):
        return JSONResponse({"error": "Access denied"}, status_code=403)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(content, encoding="utf-8")
    return JSONResponse({"status": "saved", "path": path})


# ── Sandbox Execution Endpoints ───────────────────────────────────

@app.websocket("/api/output/{project_dir}/run")
async def run_project(websocket: WebSocket, project_dir: str):
    """Run a project inside its sandbox venv."""
    await websocket.accept()
    proj_path = OUTPUT_DIR / project_dir

    if not proj_path.exists():
        await websocket.send_text(json.dumps({"type": "error", "text": "Project not found\n"}))
        await websocket.close()
        return

    sandbox = Sandbox(project_dir)

    # Step 1: Create sandbox if needed
    if not sandbox.is_ready:
        await websocket.send_text(json.dumps({"type": "info", "text": "[SANDBOX] Creating isolated Python environment...\n"}))
        create_result = await asyncio.to_thread(sandbox.create)
        if not create_result["success"]:
            await websocket.send_text(json.dumps({"type": "stderr", "text": f"Sandbox creation failed: {create_result['message']}\n"}))
            await websocket.close()
            return
        await websocket.send_text(json.dumps({"type": "info", "text": "[SANDBOX] ✓ Virtual environment created\n"}))

    # Step 2: Install dependencies
    req_file = proj_path / "requirements.txt"
    if req_file.exists():
        await websocket.send_text(json.dumps({"type": "info", "text": "[SANDBOX] Installing dependencies...\n"}))
        install_result = await asyncio.to_thread(sandbox.install_requirements)
        if install_result.get("stdout"):
            for line in install_result["stdout"].strip().split("\n")[-5:]:
                await websocket.send_text(json.dumps({"type": "stdout", "text": line + "\n"}))
        if not install_result["success"]:
            await websocket.send_text(json.dumps({"type": "stderr", "text": f"Some deps failed: {install_result.get('stderr', '')[:300]}\n"}))
        else:
            await websocket.send_text(json.dumps({"type": "info", "text": "[SANDBOX] ✓ Dependencies installed\n"}))

    # Step 3: Run main.py inside sandbox
    main_py = proj_path / "main.py"
    if not main_py.exists():
        await websocket.send_text(json.dumps({"type": "error", "text": "No main.py found in project\n"}))
        await websocket.close()
        return

    await websocket.send_text(json.dumps({"type": "info", "text": f"[SANDBOX] Running {project_dir}/main.py in isolated environment...\n"}))
    await websocket.send_text(json.dumps({"type": "info", "text": f"[SANDBOX] Python: {sandbox.python}\n"}))

    env = os.environ.copy()
    env["PYTHONPATH"] = str(proj_path)
    env["PYTHONUNBUFFERED"] = "1"

    try:
        proc = await asyncio.create_subprocess_exec(
            sandbox.python, "-u", str(main_py),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            cwd=str(proj_path), env=env,
        )
        run_procs[project_dir] = proc

        async def drain_stdout():
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                await websocket.send_text(json.dumps({"type": "stdout", "text": line.decode("utf-8", errors="replace")}))

        async def drain_stderr():
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
                await websocket.send_text(json.dumps({"type": "stderr", "text": line.decode("utf-8", errors="replace")}))

        await asyncio.gather(drain_stdout(), drain_stderr())
        await proc.wait()
        run_procs.pop(project_dir, None)
        await websocket.send_text(json.dumps({"type": "exit", "code": proc.returncode}))
    except Exception as e:
        await websocket.send_text(json.dumps({"type": "error", "text": str(e) + "\n"}))
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


@app.websocket("/api/output/{project_dir}/test")
async def test_project(websocket: WebSocket, project_dir: str):
    """Run pytest inside the project's sandbox."""
    await websocket.accept()
    proj_path = OUTPUT_DIR / project_dir

    if not proj_path.exists():
        await websocket.send_text(json.dumps({"type": "error", "text": "Project not found\n"}))
        await websocket.close()
        return

    sandbox = Sandbox(project_dir)

    # Ensure sandbox exists
    if not sandbox.is_ready:
        await websocket.send_text(json.dumps({"type": "info", "text": "[SANDBOX] Creating environment...\n"}))
        await asyncio.to_thread(sandbox.create)
        await asyncio.to_thread(sandbox.install_requirements)

    # Install pytest in sandbox
    await websocket.send_text(json.dumps({"type": "info", "text": "[SANDBOX] Installing pytest...\n"}))
    await asyncio.to_thread(sandbox.install_package, "pytest")

    await websocket.send_text(json.dumps({"type": "info", "text": f"[SANDBOX] Running pytest in isolated environment...\n"}))

    env = os.environ.copy()
    env["PYTHONPATH"] = str(proj_path)

    try:
        proc = await asyncio.create_subprocess_exec(
            sandbox.python, "-m", "pytest", ".", "-v", "--tb=short", "--no-header",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            cwd=str(proj_path), env=env,
        )
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace")
            if "PASSED" in text:
                kind = "pass"
            elif "FAILED" in text or "ERROR" in text:
                kind = "fail"
            else:
                kind = "stdout"
            await websocket.send_text(json.dumps({"type": kind, "text": text}))
        await proc.wait()
        await websocket.send_text(json.dumps({"type": "exit", "code": proc.returncode}))
    except Exception as e:
        await websocket.send_text(json.dumps({"type": "error", "text": str(e) + "\n"}))
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


@app.post("/api/output/{project_dir}/stop")
async def stop_project(project_dir: str):
    """Stop a running project."""
    proc = run_procs.get(project_dir)
    if proc:
        try:
            proc.terminate()
            await asyncio.sleep(1)
            if proc.returncode is None:
                proc.kill()
        except Exception:
            pass
        run_procs.pop(project_dir, None)
        return JSONResponse({"status": "stopped"})
    return JSONResponse({"status": "not_running"})


if __name__ == "__main__":
    llm = get_provider_info()
    print()
    print("=" * 60)
    print("  GENESIS v2 — Problem Discovery & Prototyping Engine")
    print("=" * 60)
    print(f"  LLM:      {llm['provider']} ({llm['model']})")
    print(f"  Cost:     {llm['cost']}")
    print(f"  Sandbox:  Python venv per project (isolated)")
    print(f"  SDLC:     Agile with recursive feedback loops")
    print(f"  URL:      http://localhost:8000")
    print("=" * 60)
    print()
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
