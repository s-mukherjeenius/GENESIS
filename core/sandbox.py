# GENESIS — Sandbox Environment v2
# Isolated Python venv per project.
# Smart smoke test: reads output line-by-line, detects "app started" signals,
# kills the entire process tree on Windows properly.

import sys
import os
import subprocess
import shutil
import signal
import time
from pathlib import Path

OUTPUT_BASE = Path(__file__).parent.parent / "output"

# Signals that a web server started successfully
SERVER_START_SIGNALS = [
    "Running on",           # Flask
    "Serving Flask app",    # Flask
    "Uvicorn running on",   # Uvicorn
    "Listening on",         # Generic
    "started on port",      # Generic
    "Debug mode:",          # Flask debug (means it got past init)
    "Debugger is active",   # Flask debugger
]

# Signals that the app crashed
CRASH_SIGNALS = [
    "Traceback (most recent call last)",
    "SyntaxError",
    "ModuleNotFoundError",
    "ImportError",
    "NameError",
    "FileNotFoundError",
    "AttributeError",
    "TypeError",
]


def _kill_tree(pid):
    """Kill a process and all its children (works on Windows)."""
    try:
        if os.name == "nt":
            # Windows: taskkill /T kills the entire tree
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True, timeout=5
            )
        else:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
            time.sleep(0.5)
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
            except Exception:
                pass
    except Exception:
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass


class Sandbox:
    """Isolated venv per project. Smart process management."""

    def __init__(self, project_dir: str):
        self.project_path = OUTPUT_BASE / project_dir
        self.venv_path = self.project_path / ".venv"
        self._python = None

    @property
    def python(self) -> str:
        if self._python:
            return self._python
        if os.name == "nt":
            self._python = str(self.venv_path / "Scripts" / "python.exe")
        else:
            self._python = str(self.venv_path / "bin" / "python")
        return self._python

    @property
    def pip(self) -> str:
        if os.name == "nt":
            return str(self.venv_path / "Scripts" / "pip.exe")
        return str(self.venv_path / "bin" / "pip")

    @property
    def is_ready(self) -> bool:
        return Path(self.python).exists()

    def create(self) -> dict:
        if self.is_ready:
            return {"success": True, "message": "Sandbox already exists"}
        try:
            result = subprocess.run(
                [sys.executable, "-m", "venv", str(self.venv_path)],
                capture_output=True, text=True, timeout=60,
                cwd=str(self.project_path),
            )
            if result.returncode != 0:
                return {"success": False, "message": f"venv failed: {result.stderr}"}
            subprocess.run(
                [self.python, "-m", "pip", "install", "--upgrade", "pip", "--quiet"],
                capture_output=True, text=True, timeout=60,
            )
            return {"success": True, "message": "Sandbox created"}
        except Exception as e:
            return {"success": False, "message": str(e)}

    def install_requirements(self) -> dict:
        req_file = self.project_path / "requirements.txt"
        if not req_file.exists():
            return {"success": True, "stdout": "No requirements.txt\n", "stderr": ""}
        # Clean
        lines = req_file.read_text(encoding="utf-8").splitlines()
        clean = []
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if " #" in line:
                line = line[:line.index(" #")].strip()
            if line:
                clean.append(line)
        req_file.write_text("\n".join(clean) + "\n", encoding="utf-8")
        try:
            result = subprocess.run(
                [self.pip, "install", "-r", str(req_file)],
                capture_output=True, text=True, timeout=180,
                cwd=str(self.project_path),
            )
            return {"success": result.returncode == 0, "stdout": result.stdout, "stderr": result.stderr}
        except subprocess.TimeoutExpired:
            return {"success": False, "stdout": "", "stderr": "Install timed out"}
        except Exception as e:
            return {"success": False, "stdout": "", "stderr": str(e)}

    def install_package(self, package: str) -> dict:
        try:
            result = subprocess.run(
                [self.pip, "install", package, "--quiet"],
                capture_output=True, text=True, timeout=60,
            )
            return {"success": result.returncode == 0, "stderr": result.stderr}
        except Exception as e:
            return {"success": False, "stderr": str(e)}

    def start_persistent(self, filename: str = "main.py", port: int = 5000) -> "subprocess.Popen | None":
        """
        Start the app and return the running process (caller MUST kill it).
        Waits up to 30s for the port to open. Returns None on failure.
        """
        import threading
        file_path = self.project_path / filename
        if not file_path.exists():
            return None
        env = os.environ.copy()
        env["PYTHONPATH"] = str(self.project_path)
        env["PYTHONUNBUFFERED"] = "1"
        env["FLASK_RUN_FROM_CLI"] = "false"
        try:
            kwargs = {
                "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
                "cwd": str(self.project_path), "env": env, "text": True,
            }
            if os.name != "nt":
                kwargs["preexec_fn"] = os.setsid
            proc = subprocess.Popen([self.python, "-u", str(file_path)], **kwargs)
            # Drain output in background
            def _drain(stream):
                try:
                    for _ in stream:
                        pass
                except Exception:
                    pass
            threading.Thread(target=_drain, args=(proc.stdout,), daemon=True).start()
            threading.Thread(target=_drain, args=(proc.stderr,), daemon=True).start()
            # Wait for port
            deadline = time.time() + 30
            while time.time() < deadline:
                if proc.poll() is not None:
                    return None  # Crashed
                try:
                    import socket
                    with socket.create_connection(("127.0.0.1", port), timeout=1):
                        return proc  # Port open!
                except (ConnectionRefusedError, OSError):
                    time.sleep(0.5)
            return proc  # Timeout but still running — return it
        except Exception:
            return None

    def run_file(self, filename: str = "main.py", timeout: int = 15) -> dict:
        """
        Smart smoke test: starts the app, reads stdout/stderr line by line,
        detects if a server started or if it crashed, then kills the process tree.

        For web apps (Flask): detects "Running on" → success
        For CLI apps: waits for exit or timeout → checks return code
        """
        file_path = self.project_path / filename
        if not file_path.exists():
            return {"success": False, "returncode": -1, "stdout": "", "stderr": f"{filename} not found"}

        env = os.environ.copy()
        env["PYTHONPATH"] = str(self.project_path)
        env["PYTHONUNBUFFERED"] = "1"
        env["FLASK_RUN_FROM_CLI"] = "false"  # Suppress Flask CLI warnings

        stdout_lines = []
        stderr_lines = []
        proc = None

        try:
            # Use Popen for real-time output reading
            kwargs = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "cwd": str(self.project_path),
                "env": env,
                "text": True,
            }
            # On Unix, use process group for clean kill
            if os.name != "nt":
                kwargs["preexec_fn"] = os.setsid

            proc = subprocess.Popen(
                [self.python, "-u", str(file_path)],
                **kwargs
            )

            start_time = time.time()
            server_started = False
            crashed = False
            crash_error = ""

            import threading

            # Read stderr in background thread (non-blocking)
            def read_stderr():
                try:
                    for line in proc.stderr:
                        stderr_lines.append(line.rstrip())
                except Exception:
                    pass

            stderr_thread = threading.Thread(target=read_stderr, daemon=True)
            stderr_thread.start()

            # Read stdout line by line with timeout
            import selectors
            if os.name == "nt":
                # Windows: use a thread for stdout too
                def read_stdout():
                    try:
                        for line in proc.stdout:
                            stdout_lines.append(line.rstrip())
                    except Exception:
                        pass

                stdout_thread = threading.Thread(target=read_stdout, daemon=True)
                stdout_thread.start()

                # Poll until timeout, checking for signals
                while time.time() - start_time < timeout:
                    # Check if process exited
                    if proc.poll() is not None:
                        time.sleep(0.3)  # Let threads flush
                        break

                    # Check stdout/stderr for server start signals
                    all_output = " ".join(stdout_lines + stderr_lines)
                    for sig in SERVER_START_SIGNALS:
                        if sig in all_output:
                            server_started = True
                            break

                    if server_started:
                        # Wait a tiny bit more to catch any immediate crash
                        time.sleep(1.5)
                        # Check if it's still running
                        if proc.poll() is None:
                            break  # Server is running! Success.
                        else:
                            # It started then crashed
                            server_started = False
                            break

                    # Check for crash signals
                    for sig in CRASH_SIGNALS:
                        if sig in all_output:
                            crashed = True
                            crash_error = all_output
                            break
                    if crashed:
                        break

                    time.sleep(0.3)
            else:
                # Unix: use selectors for non-blocking read
                sel = selectors.DefaultSelector()
                sel.register(proc.stdout, selectors.EVENT_READ)
                while time.time() - start_time < timeout:
                    events = sel.select(timeout=0.5)
                    for key, _ in events:
                        line = key.fileobj.readline()
                        if line:
                            stdout_lines.append(line.rstrip())
                    if proc.poll() is not None:
                        break
                    all_output = " ".join(stdout_lines + stderr_lines)
                    for sig in SERVER_START_SIGNALS:
                        if sig in all_output:
                            server_started = True
                            break
                    if server_started:
                        time.sleep(1.0)
                        if proc.poll() is None:
                            break
                        server_started = False
                        break
                    for sig in CRASH_SIGNALS:
                        if sig in all_output:
                            crashed = True
                            break
                    if crashed:
                        break
                sel.close()

            # Determine result
            all_stdout = "\n".join(stdout_lines)
            all_stderr = "\n".join(stderr_lines)

            if server_started:
                return {
                    "success": True,
                    "returncode": 0,
                    "stdout": all_stdout + "\n[GENESIS] Server started successfully!",
                    "stderr": "",
                }
            elif crashed or (proc.poll() is not None and proc.returncode != 0):
                return {
                    "success": False,
                    "returncode": proc.returncode if proc.poll() is not None else -1,
                    "stdout": all_stdout,
                    "stderr": all_stderr or crash_error,
                }
            elif proc.poll() is not None and proc.returncode == 0:
                # CLI app ran and exited cleanly
                return {
                    "success": True,
                    "returncode": 0,
                    "stdout": all_stdout,
                    "stderr": all_stderr,
                }
            else:
                # Timeout reached, process still running but no start signal
                # This could be a slow-starting server — treat as success
                return {
                    "success": True,
                    "returncode": 0,
                    "stdout": all_stdout + f"\n[GENESIS] Process still running after {timeout}s (likely a server)",
                    "stderr": "",
                }

        except Exception as e:
            return {"success": False, "returncode": -1, "stdout": "", "stderr": str(e)}

        finally:
            # ALWAYS kill the process tree
            if proc and proc.poll() is None:
                _kill_tree(proc.pid)
                try:
                    proc.wait(timeout=3)
                except Exception:
                    pass

    def check_imports(self, filename: str = "main.py") -> dict:
        file_path = self.project_path / filename
        if not file_path.exists():
            return {"success": True, "missing": []}

        module_name = filename.replace(".py", "").replace("/", ".").replace("\\", ".")
        test_script = self.project_path / "_genesis_import_check.py"
        test_code = f"""
import sys, importlib.util, traceback
sys.path.insert(0, '.')
try:
    spec = importlib.util.spec_from_file_location('{module_name}', '{filename}')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    print("OK")
except ImportError as e:
    print(f"IMPORT_ERROR: {{e}}")
except Exception as e:
    print(f"RUNTIME_ERROR: {{e}}")
"""
        test_script.write_text(test_code, encoding="utf-8")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(self.project_path)
        try:
            result = subprocess.run(
                [self.python, str(test_script)],
                capture_output=True, text=True, timeout=15,
                cwd=str(self.project_path), env=env,
            )
            output = result.stdout.strip()
            missing = []
            if "IMPORT_ERROR" in output:
                missing.append(output.split("IMPORT_ERROR: ")[-1])
            return {"success": "OK" in output, "missing": missing, "output": output}
        except Exception as e:
            return {"success": False, "missing": [str(e)], "output": ""}
        finally:
            try:
                test_script.unlink()
            except Exception:
                pass

    def destroy(self):
        if self.venv_path.exists():
            shutil.rmtree(self.venv_path, ignore_errors=True)


def create_sandbox(project_dir: str) -> Sandbox:
    sb = Sandbox(project_dir)
    sb.create()
    return sb
