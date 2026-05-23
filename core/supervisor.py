# GENESIS — Supervisor v4
# Enterprise-grade telemetry with real-time detailed logging.
# Every agent operation is traced: timing, sizes, decisions, context flow.

import uuid
import json
import re
import asyncio
import time as _time
from pathlib import Path
from datetime import datetime

from core.state import PipelineState
from core.llm import get_provider_info
from core.sandbox import Sandbox
from agents.scout_agent import ScoutAgent
from agents.gap_agent import GapAgent
from agents.research_agent import ResearchAgent
from agents.product_manager_agent import ProductManagerAgent
from agents.architect_agent import ArchitectAgent
from agents.project_manager_agent import ProjectManagerAgent
from agents.builder_agent import BuilderAgent
from agents.tester_agent import TesterAgent
from core.llm import get_last_provider, get_call_stats, _init_last_provider

OUTPUT_BASE = Path(__file__).parent.parent / "output"

MAX_DETERMINISTIC_CYCLES = 4
MAX_SANDBOX_CYCLES = 3
MAX_ARCH_CYCLES = 2
MAX_DEP_FIX = 3


class SDLCMemory:
    def __init__(self):
        self.errors_seen = []
        self.fixes_applied = []
        self.files_created = []
        self.sandbox_crashes = []
        self.cycle_count = 0
        self.timings = {}  # stage → seconds

    def record_error(self, error: str):
        self.errors_seen.append(error)

    def record_fix(self, filename: str, description: str):
        self.fixes_applied.append({"file": filename, "desc": description, "cycle": self.cycle_count})

    def was_already_fixed(self, filename: str, error_type: str) -> bool:
        for fix in self.fixes_applied:
            if fix["file"] == filename and error_type.lower() in fix["desc"].lower():
                return True
        return False

    def get_context_for_builder(self) -> str:
        if not self.errors_seen and not self.fixes_applied:
            return ""
        parts = []
        if self.errors_seen:
            parts.append("PREVIOUS ERRORS:\n" + "\n".join(f"  - {e[:150]}" for e in self.errors_seen[-5:]))
        if self.fixes_applied:
            parts.append("FIXES ATTEMPTED:\n" + "\n".join(f"  - {f['file']}: {f['desc'][:100]}" for f in self.fixes_applied[-5:]))
        if self.sandbox_crashes:
            parts.append("RUNTIME CRASHES:\n" + "\n".join(f"  - {c[:200]}" for c in self.sandbox_crashes[-3:]))
        return "\n\n".join(parts)

    def summary(self) -> str:
        total = sum(self.timings.values())
        return f"{len(self.errors_seen)} errors, {len(self.fixes_applied)} fixes, {len(self.sandbox_crashes)} crashes, {total:.1f}s total"


class Supervisor:
    def __init__(self, log_callback=None, input_callback=None):
        self.log_callback = log_callback
        self.input_callback = input_callback  # async fn(dict) -> dict for user prompts

    async def _emit(self, state, agent, message):
        state.log(agent, message)
        if self.log_callback:
            try:
                await self.log_callback(state.logs[-1])
            except Exception:
                pass
        await asyncio.sleep(0)

    async def _sub(self, state, agent, message):
        await self._emit(state, agent, f"   ↳ {message}")

    async def _detail(self, state, agent, message):
        """Fine-grained detail log — indented deeper."""
        await self._emit(state, agent, f"      · {message}")

    async def _run_with_heartbeat(self, state, agent, description, func, *args,
                                    max_wait: int = 180):
        """
        Run func(*args) in a thread with periodic heartbeat logs.
        Hard timeout = max_wait seconds (default 3 min). Raises TimeoutError if exceeded.
        """
        INTERVAL = 20
        msgs = [
            f"💭 {description}...",
            f"💭 {description}... (LLM processing)",
            f"💭 {description}... (still working)",
            f"💭 {description}... (generating response)",
            f"💭 {description}... (almost done)",
            f"💭 {description}... (finalizing)",
        ]
        done = asyncio.Event()
        result = [None]
        error  = [None]

        async def heartbeat():
            i = 0
            elapsed = 0
            while not done.is_set():
                try:
                    await asyncio.wait_for(done.wait(), timeout=INTERVAL)
                    break
                except asyncio.TimeoutError:
                    elapsed += INTERVAL
                    await self._sub(state, agent, msgs[i % len(msgs)])
                    i += 1
                    if elapsed >= max_wait:
                        await self._sub(state, agent,
                            f"⏰ Hard timeout ({max_wait}s) — aborting LLM call")
                        done.set()  # Unblock
                        error[0] = TimeoutError(
                            f"{description} exceeded {max_wait}s timeout")
                        return

        async def worker():
            try:
                result[0] = await asyncio.to_thread(func, *args)
            except Exception as e:
                error[0] = e
            finally:
                done.set()

        await asyncio.gather(heartbeat(), worker())
        if error[0]:
            raise error[0]
        # Log which LLM provider handled this
        provider = get_last_provider()
        if provider and provider != "none":
            pnames = {"groq": "Groq/llama-3.3-70b", "gemini": "Gemini/2.5-flash", "ollama": "Ollama/local"}
            await self._detail(state, agent, f"Engine: {pnames.get(provider, provider)}")
        return result[0]

    async def _prompt_user(self, state, questions: list, title: str = "Setup Required") -> dict:
        """
        Pause the pipeline, broadcast questions to the UI, and wait for answers.
        Returns a dict of {question_id: answer_text}.
        """
        if not self.input_callback:
            return {}
        payload = {"title": title, "questions": questions}
        await self._emit(state, "SYSTEM", f"⏸ USER INPUT REQUIRED — {title}")
        for q in questions:
            await self._sub(state, "SYSTEM", f"❓ {q.get('label', q.get('id', '?'))}")
        answers = await self.input_callback(payload)
        if answers:
            await self._emit(state, "SYSTEM", f"✓ User answered {len(answers)} question(s) — resuming pipeline")
        else:
            await self._emit(state, "SYSTEM", "⚠️ No answers received — using defaults")
        return answers

    async def _detect_setup_needs(self, state: PipelineState) -> list:
        """
        After research, check if the solution will need any user-provided info.
        Returns a list of question dicts: {id, label, type, placeholder, required, hint}
        """
        title = str(state.problem_title or "").lower()
        concept = str(state.solution_concept or "").lower()
        requirements = str(state.key_requirements or "").lower()
        research = str(state.research_findings or "").lower()
        combined = f"{title} {concept} {requirements} {research}"

        questions = []

        # API key detection
        api_signals = ["openai", "gemini", "anthropic", "stripe", "twilio", "sendgrid",
                       "google maps", "mapbox", "weather api", "api key", "access token",
                       "oauth", "webhook", "slack api", "github api", "twitter api"]
        for sig in api_signals:
            if sig in combined:
                service = sig.replace(" api", "").replace("_", " ").title()
                qid = sig.replace(" ", "_").replace("-", "_") + "_key"
                if not any(q["id"] == qid for q in questions):
                    questions.append({
                        "id": qid,
                        "label": f"{service} API Key",
                        "type": "password",
                        "placeholder": f"Paste your {service} API key here",
                        "required": False,
                        "hint": f"Leave blank to use mock/demo mode. Get it from the {service} developer console."
                    })

        # Chrome extension: always needs manual install step
        if any(k in combined for k in ["chrome", "browser extension", "chrome extension", "tab", "keyboard layout"]):
            questions.append({
                "id": "chrome_extension_note",
                "label": "Chrome Extension Install Path (optional)",
                "type": "text",
                "placeholder": "e.g. C:/Users/you/Desktop or leave blank",
                "required": False,
                "hint": "The extension will be saved to your output folder. Load it in Chrome via chrome://extensions → Developer Mode → Load Unpacked."
            })

        # Email/SMTP
        if any(k in combined for k in ["email", "smtp", "send mail", "notification"]):
            questions.append({
                "id": "smtp_host",
                "label": "SMTP Host (for email sending)",
                "type": "text",
                "placeholder": "e.g. smtp.gmail.com (leave blank for demo mode)",
                "required": False,
                "hint": "Leave blank and the app will log emails instead of sending them."
            })

        return questions

    async def run(self, state: PipelineState, domain_focus: str = ""):
        state.run_id = str(uuid.uuid4())[:8]
        state.started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        state.status = "running"
        pipeline_start = _time.time()

        llm_info = get_provider_info()
        _init_last_provider()  # Set badge to primary provider immediately
        memory = SDLCMemory()

        # ── PIPELINE HEADER ───────────────────────────────────────
        await self._emit(state, "SYSTEM", "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        await self._emit(state, "SYSTEM", f"  GENESIS v2 — Autonomous Prototyping Engine")
        await self._emit(state, "SYSTEM", f"  Run ID: {state.run_id} | Started: {state.started_at}")
        await self._emit(state, "SYSTEM", f"  LLM: {llm_info['provider']} ({llm_info['model']})")
        await self._emit(state, "SYSTEM", f"  Mode: Intelligent SDLC with shared context memory")
        await self._emit(state, "SYSTEM", "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

        try:
            # ══════════════════════════════════════════════════════
            # STAGE 1: SCOUT — Problem Discovery (or Custom Problem bypass)
            # ══════════════════════════════════════════════════════
            t0 = _time.time()
            await self._emit(state, "SCOUT", "▶ ═══ STAGE 1/6: PROBLEM DISCOVERY ═══")

            if state.custom_problem:
                # ── Custom problem mode: skip scraping, use user input ──
                await self._sub(state, "SCOUT", "📝 Custom problem statement provided — skipping discovery")
                await self._sub(state, "SCOUT", f"Problem: {state.custom_problem[:200]}")
                # Ask the LLM to parse the problem statement into structured fields
                from core.llm import query_llm_json
                parse_prompt = f"""Parse this problem statement into structured fields.

PROBLEM: {state.custom_problem}

Respond ONLY with JSON:
{{
  "title": "concise 6-10 word title",
  "description": "1-2 sentence expanded description",
  "domain": "one of: healthcare/finance/education/productivity/ecommerce/creative/devtools/other",
  "tags": ["tag1", "tag2", "tag3"],
  "user_pain": "what specific frustration does the user have?"
}}"""
                parsed = await asyncio.to_thread(query_llm_json, parse_prompt)
                state.problem_title = str(parsed.get("title") or state.custom_problem[:60])
                state.problem_description = str(parsed.get("description") or state.custom_problem)
                state.problem_domain = str(parsed.get("domain") or "productivity")
                state.problem_tags = parsed.get("tags") or []
                state.problem_user_pain = str(parsed.get("user_pain") or state.custom_problem)
                state.problem_source = "User-supplied custom problem"
                state.discovered_problems = [{"title": state.problem_title, "source": "custom"}]
                elapsed = _time.time() - t0
                memory.timings['scout'] = elapsed
                await self._emit(state, "SCOUT", f"🎯 PROBLEM: {state.problem_title}")
                await self._detail(state, "SCOUT", f"Domain: {state.problem_domain}")
                await self._emit(state, "SCOUT", f"✓ Custom problem parsed [{elapsed:.1f}s]")
            else:
                # ── Auto-discovery mode: scrape Reddit / HN ──
                if domain_focus:
                    await self._sub(state, "SCOUT", f"Domain filter applied: '{domain_focus}'")
                else:
                    await self._sub(state, "SCOUT", "No domain filter — scanning all categories")

                await self._sub(state, "SCOUT", "Initializing data sources...")
                await self._detail(state, "SCOUT", "Source 1: Reddit API (r/SomebodyMakeThis, r/AppIdeas, r/smallbusiness, r/startups)")
                await self._detail(state, "SCOUT", "Source 2: Reddit API (r/SideProject, r/InternetIsBeautiful)")
                await self._detail(state, "SCOUT", "Source 3: HackerNews (Show HN, Ask HN)")
                await self._sub(state, "SCOUT", "Fetching posts from all sources...")

                scout = ScoutAgent(domain_focus=domain_focus)
                await self._run_with_heartbeat(state, "SCOUT", "Scanning sources", scout.run, state)

                elapsed = _time.time() - t0
                memory.timings['scout'] = elapsed
                n_candidates = len(state.discovered_problems)

                await self._sub(state, "SCOUT", f"Fetched {n_candidates} candidate problems in {elapsed:.1f}s")
                for i, prob in enumerate(state.discovered_problems[:5]):
                    title = str(prob.get('title', prob) if isinstance(prob, dict) else prob)[:80]
                    await self._detail(state, "SCOUT", f"Candidate {i+1}: {title}")
                if n_candidates > 5:
                    await self._detail(state, "SCOUT", f"...and {n_candidates - 5} more candidates evaluated")

                await self._sub(state, "SCOUT", "LLM scoring candidates on: feasibility, pain severity, market size, buildability...")
                await self._emit(state, "SCOUT", f"🎯 SELECTED: {state.problem_title}")
                await self._detail(state, "SCOUT", f"Domain: {state.problem_domain}")
                await self._detail(state, "SCOUT", f"Source: {state.problem_source}")
                await self._detail(state, "SCOUT", f"Pain: {str(state.problem_user_pain or '')[:250]}")
                tags = state.problem_tags if isinstance(state.problem_tags, list) else []
                if tags:
                    await self._detail(state, "SCOUT", f"Tags: {', '.join(str(t) for t in tags)}")
                await self._emit(state, "SCOUT", f"✓ Problem discovery complete [{elapsed:.1f}s]")

            # ══════════════════════════════════════════════════════
            # STAGE 2: GAP ANALYSIS — Market Research
            # ══════════════════════════════════════════════════════
            t0 = _time.time()
            await self._emit(state, "GAP", "▶ ═══ STAGE 2/6: MARKET GAP ANALYSIS ═══")
            await self._sub(state, "GAP", f"Analyzing market for: '{state.problem_title}'")
            await self._sub(state, "GAP", "Searching for existing solutions across multiple sources...")
            await self._detail(state, "GAP", "Query 1: DuckDuckGo — free tools and open source alternatives")
            await self._detail(state, "GAP", "Query 2: DuckDuckGo — ProductHunt and GitHub repositories")
            await self._detail(state, "GAP", "Query 3: DuckDuckGo — commercial solutions and SaaS products")

            gap = GapAgent()
            await self._run_with_heartbeat(state, "GAP", "Analyzing market gaps", gap.run, state)

            elapsed = _time.time() - t0
            memory.timings['gap'] = elapsed
            n_solutions = len(state.existing_solutions)

            await self._sub(state, "GAP", f"Web search returned {n_solutions} existing solutions [{elapsed:.1f}s]")
            if state.existing_solutions:
                for sol in state.existing_solutions[:5]:
                    name = sol.get('name', '?')
                    limit = sol.get('limitation', '?')
                    await self._detail(state, "GAP", f"→ {name}: {limit}")
            else:
                await self._detail(state, "GAP", "No direct competitors found — significant whitespace in market")

            await self._sub(state, "GAP", "LLM evaluating market opportunity: demand, competition, feasibility...")
            await self._emit(state, "GAP", f"📊 Gap Score: {state.gap_score}/10")
            await self._detail(state, "GAP", f"Assessment: {str(state.gap_summary or '')[:300]}")
            await self._emit(state, "GAP", f"✓ Gap analysis complete [{elapsed:.1f}s]")

            # ══════════════════════════════════════════════════════
            # STAGE 3: RESEARCH — Deep Requirements Gathering
            # ══════════════════════════════════════════════════════
            t0 = _time.time()
            await self._emit(state, "RESEARCH", "▶ ═══ STAGE 3/6: DEEP RESEARCH ═══")
            await self._sub(state, "RESEARCH", "Gathering user personas, requirements, and constraints...")
            await self._detail(state, "RESEARCH", "Phase 1: Web search for user requirements and feature expectations")
            await self._detail(state, "RESEARCH", "Phase 2: Analyzing how users currently solve this problem")
            await self._detail(state, "RESEARCH", "Phase 3: Identifying technical patterns and approaches")
            await self._detail(state, "RESEARCH", "Phase 4: LLM synthesizing findings into actionable specifications")

            researcher = ResearchAgent()
            await self._run_with_heartbeat(state, "RESEARCH", "Researching requirements", researcher.run, state)

            elapsed = _time.time() - t0
            memory.timings['research'] = elapsed

            tu = str(state.target_users) if state.target_users else "General users"
            await self._sub(state, "RESEARCH", f"Target user persona identified [{elapsed:.1f}s]")
            await self._detail(state, "RESEARCH", f"Users: {tu[:250]}")

            reqs = state.key_requirements if isinstance(state.key_requirements, list) else []
            await self._sub(state, "RESEARCH", f"Extracted {len(reqs)} functional requirements:")
            for i, req in enumerate(reqs[:6]):
                await self._detail(state, "RESEARCH", f"REQ-{i+1}: {str(req)[:150]}")

            cons = state.constraints if isinstance(state.constraints, list) else []
            if cons:
                await self._sub(state, "RESEARCH", f"Identified {len(cons)} constraints:")
                for con in cons[:4]:
                    await self._detail(state, "RESEARCH", f"CON: {str(con)[:120]}")

            findings = str(state.research_findings or '')
            if findings:
                await self._sub(state, "RESEARCH", f"Research findings: {len(findings)} chars of analysis")
                # Show first sentence
                first_sentence = findings.split('.')[0][:150]
                await self._detail(state, "RESEARCH", f"Summary: {first_sentence}...")

            await self._emit(state, "RESEARCH", f"✓ Research complete — {len(reqs)} requirements, {len(cons)} constraints [{elapsed:.1f}s]")

            # ══════════════════════════════════════════════════════
            # STAGE 3b: PRODUCT MANAGER — User Stories & Acceptance Criteria
            # ══════════════════════════════════════════════════════
            t0pm = _time.time()
            await self._emit(state, "RESEARCH", "▶ ═══ PRODUCT MANAGER: DEFINING USER STORIES ═══")
            await self._sub(state, "RESEARCH", "Translating problem into user stories + acceptance criteria...")
            pm_agent = ProductManagerAgent()
            await self._run_with_heartbeat(state, "RESEARCH", "Defining product", pm_agent.run, state)
            pm_elapsed = _time.time() - t0pm
            memory.timings['product_manager'] = pm_elapsed
            await self._sub(state, "RESEARCH", f"📋 Vision: {str(state.product_vision or '')[:120]}")
            await self._sub(state, "RESEARCH", f"📋 {len(state.user_stories)} user stories | {len(state.acceptance_criteria)} acceptance criteria | {len(state.delivery_checklist)} done criteria")
            for us in state.user_stories[:3]:
                await self._detail(state, "RESEARCH", f"{us.get('id','')}: [{us.get('priority','')}] {us.get('role','')} wants to {str(us.get('want',''))[:70]}")
            await self._emit(state, "RESEARCH", f"✓ Product definition complete [{pm_elapsed:.1f}s]")

            # ══════════════════════════════════════════════════════
            # SETUP DETECTION — Prompt user for API keys etc. before build
            # ══════════════════════════════════════════════════════
            setup_questions = await self._detect_setup_needs(state)
            if setup_questions:
                state.setup_requirements = [q["id"] for q in setup_questions]
                answers = await self._prompt_user(
                    state, setup_questions,
                    title=f"Setup for: {state.problem_title}"
                )
                state.setup_answers = answers
                # Build a human-readable setup guide from the answers
                setup_lines = []
                for q in setup_questions:
                    ans = answers.get(q["id"], "")
                    hint = q.get("hint", "")
                    if ans:
                        setup_lines.append(f"- {q['label']}: PROVIDED")
                    else:
                        setup_lines.append(f"- {q['label']}: not provided — app will use demo/mock mode")
                    if hint:
                        setup_lines.append(f"  💡 {hint}")
                state.user_setup_instructions = "\n".join(setup_lines)

            # ══════════════════════════════════════════════════════
            # STAGE 4-6: INTELLIGENT SDLC
            # ══════════════════════════════════════════════════════
            total_context = len(str(state.problem_title)) + len(str(state.research_findings)) + len(str(state.gap_summary))
            await self._emit(state, "SYSTEM", "━━━ ENTERING INTELLIGENT SDLC ━━━")
            await self._sub(state, "SYSTEM", f"Accumulated context: ~{total_context:,} chars from 3 previous stages")
            await self._sub(state, "SYSTEM", f"SDLC Memory initialized: tracking errors, fixes, and crashes across cycles")
            await self._sub(state, "SYSTEM", f"Max architecture cycles: {MAX_ARCH_CYCLES} | Max test cycles: {MAX_DETERMINISTIC_CYCLES} | Max sandbox retries: {MAX_SANDBOX_CYCLES}")

            architect  = ArchitectAgent()
            proj_mgr   = ProjectManagerAgent()
            builder    = BuilderAgent()
            tester     = TesterAgent()

            for arch_cycle in range(MAX_ARCH_CYCLES):
                memory.cycle_count = arch_cycle

                if arch_cycle > 0:
                    await self._emit(state, "SYSTEM", f"━━━ SDLC REDESIGN #{arch_cycle + 1} ━━━")
                    await self._sub(state, "SYSTEM", f"Architect receiving {len(memory.errors_seen)} errors and {len(memory.sandbox_crashes)} crash reports from previous cycle")

                # ── STAGE 4: ARCHITECT ────────────────────────────
                t0 = _time.time()
                await self._emit(state, "ARCHITECT", f"▶ ═══ STAGE 4/6: ARCHITECTURE DESIGN {'(REDESIGN)' if arch_cycle > 0 else ''} ═══")
                await self._sub(state, "ARCHITECT", "Analyzing requirements and designing solution architecture...")
                await self._detail(state, "ARCHITECT", f"Input: {len(reqs)} requirements, {len(cons)} constraints, gap score {state.gap_score}/10")
                if arch_cycle > 0:
                    await self._detail(state, "ARCHITECT", f"Failure context injected: {len(memory.errors_seen)} previous errors")

                await self._run_with_heartbeat(state, "ARCHITECT", "Designing architecture", architect.run, state)

                elapsed = _time.time() - t0
                memory.timings['architect'] = elapsed

                await self._sub(state, "ARCHITECT", f"Architecture designed in {elapsed:.1f}s")
                await self._detail(state, "ARCHITECT", f"Project: {state.project_name}")
                await self._detail(state, "ARCHITECT", f"Type: {state.prototype_type}")
                await self._detail(state, "ARCHITECT", f"Stack: {state.tech_stack}")
                await self._detail(state, "ARCHITECT", f"Concept: {str(state.solution_concept or '')[:250]}")

                await self._emit(state, "ARCHITECT", f"📋 File plan: {len(state.file_plan)} files")
                for f in state.file_plan:
                    kc = f.get('key_contents', '')[:100]
                    await self._detail(state, "ARCHITECT", f"📄 {f.get('filename')} — {f.get('purpose', '')} | Contents: {kc}")
                await self._emit(state, "ARCHITECT", f"✓ Architecture ready [{elapsed:.1f}s]")

                # Log contract summary
                contract = state.technical_contract
                if contract:
                    await self._emit(state, "ARCHITECT", "📄 Technical Contract produced")
                    await self._detail(state, "ARCHITECT", f"API endpoints: {len(contract.get('api_endpoints', {}))} | HTML IDs: {len(contract.get('html_element_ids', {}))} | CSS classes: {len(contract.get('css_classes', {}))} | DB tables: {len(contract.get('db_tables', {}))}")
                    await self._detail(state, "ARCHITECT", "Contract shared with ALL builder sub-agents — IDs/routes/classes locked")

                # ── PROJECT MANAGER: Sprint Planning ────────────────
                t0spr = _time.time()
                await self._emit(state, "ARCHITECT", "▶ ═══ PROJECT MANAGER: SPRINT PLANNING ═══")
                await self._sub(state, "ARCHITECT", "Ordering build tasks by dependency + assigning specialist roles...")
                try:
                    await self._run_with_heartbeat(state, "ARCHITECT", "Planning sprint",
                                                    proj_mgr.plan_sprint, state, max_wait=45)
                except (TimeoutError, Exception) as _spr_err:
                    await self._sub(state, "ARCHITECT",
                        f"⚠️ Sprint planner timed out — using default file-type-based ordering")
                    state.sprint_plan    = proj_mgr._default_sprint_plan(state.file_plan)
                    state.build_assignments = proj_mgr._default_assignments(state.file_plan)
                spr_elapsed = _time.time() - t0spr
                await self._sub(state, "ARCHITECT", f"📊 Sprint plan: {len(state.sprint_plan)} tasks ordered")
                for task in state.sprint_plan[:8]:
                    role  = task.get('role','?').replace('_',' ')
                    fname = task.get('filename','?')
                    await self._detail(state, "ARCHITECT", f"  [{task.get('order',0)}] {fname} → {role}")
                await self._emit(state, "ARCHITECT", f"✓ Sprint plan ready [{spr_elapsed:.1f}s]")

                # ── STAGE 5: BUILD ────────────────────────────────
                t0 = _time.time()
                state.generated_files = {}
                await self._emit(state, "BUILDER", f"▶ ═══ STAGE 5/6: CODE GENERATION ═══")
                await self._sub(state, "BUILDER", f"Building {len(state.file_plan)} files with full product spec injection...")
                await self._detail(state, "BUILDER", f"Product spec size: ~{len(str(state.problem_title)) + len(str(state.solution_concept)) + len(str(state.research_findings)):,} chars")
                await self._detail(state, "BUILDER", f"Context includes: problem, pain, users, gap analysis, research, requirements, architecture")

                for i, fe in enumerate(state.file_plan):
                    fname = fe.get("filename", f"file_{i}")
                    purpose = fe.get("purpose", "")
                    kc = fe.get("key_contents", "")

                    file_start = _time.time()
                    await self._sub(state, "BUILDER", f"[{i+1}/{len(state.file_plan)}] Generating {fname}...")

                    # Show which specialist sub-agent will build this file
                    role = state.build_assignments.get(fname, "")
                    role_display = {
                        "backend_engineer":     "🔧 Backend Engineer   (Python/Flask)",
                        "frontend_engineer":    "🎨 Frontend Engineer  (HTML/Jinja2)",
                        "ui_engineer":          "🖌️ UI Engineer        (CSS/Styling)",
                        "integration_engineer": "⚡ Integration Eng.  (JavaScript/API)",
                        "extension_engineer":   "🔌 Extension Engineer (Chrome Ext)",
                        "devops_engineer":      "🏗️ DevOps Engineer    (Config/Deps)",
                        "tech_writer":          "📝 Tech Writer        (Docs)",
                    }.get(role, f"🤖 {role or 'Auto'}")
                    await self._detail(state, "BUILDER", f"Specialist: {role_display}")

                    if fname == "requirements.txt":
                        await self._detail(state, "BUILDER", "Using deterministic import scanner (no LLM)")
                    else:
                        # Show what context the builder has
                        n_existing = len(state.generated_files)
                        existing_chars = sum(len(str(v)) for v in state.generated_files.values())
                        await self._detail(state, "BUILDER", f"Purpose: {purpose}")
                        if kc:
                            await self._detail(state, "BUILDER", f"Expected: {kc[:120]}")
                        await self._detail(state, "BUILDER", f"Context: {n_existing} files already built ({existing_chars:,} chars)")
                        await self._detail(state, "BUILDER", "Sending to LLM: product spec + existing files + build rules...")

                    await self._run_with_heartbeat(state, "BUILDER", f"Writing {fname}", builder.build_file, state, fe)

                    size = len(state.generated_files.get(fname, ""))
                    file_elapsed = _time.time() - file_start

                    if fname.endswith(".py"):
                        # Count functions/classes/routes
                        code = str(state.generated_files.get(fname, ""))
                        n_funcs = code.count("def ")
                        n_routes = code.count("@app.route")
                        n_imports = len([l for l in code.split("\n") if l.strip().startswith("import ") or l.strip().startswith("from ")])
                        await self._sub(state, "BUILDER", f"[{i+1}/{len(state.file_plan)}] ✓ {fname} — {size:,} chars | {n_funcs} functions, {n_routes} routes, {n_imports} imports [{file_elapsed:.1f}s]")
                    elif fname.endswith(".html"):
                        code = str(state.generated_files.get(fname, ""))
                        n_forms = code.count("<form")
                        n_scripts = code.count("<script")
                        await self._sub(state, "BUILDER", f"[{i+1}/{len(state.file_plan)}] ✓ {fname} — {size:,} chars | {n_forms} forms, {n_scripts} scripts [{file_elapsed:.1f}s]")
                    else:
                        await self._sub(state, "BUILDER", f"[{i+1}/{len(state.file_plan)}] ✓ {fname} — {size:,} chars [{file_elapsed:.1f}s]")

                build_elapsed = _time.time() - t0
                memory.timings['build'] = build_elapsed
                total_chars = sum(len(str(v)) for v in state.generated_files.values())
                await self._emit(state, "BUILDER", f"✓ Build complete — {len(state.generated_files)} files, {total_chars:,} total chars [{build_elapsed:.1f}s]")

                # ── STAGE 6: TEST ─────────────────────────────────
                await self._emit(state, "TESTER", f"▶ ═══ STAGE 6/6: VALIDATION & TESTING ═══")

                # ── PHASE A: Deterministic checks ─────────────────
                t0 = _time.time()
                deterministic_clean = False
                for d_cycle in range(MAX_DETERMINISTIC_CYCLES):
                    cl = f"[Check {d_cycle+1}/{MAX_DETERMINISTIC_CYCLES}]"
                    await self._emit(state, "TESTER", f"▶ {cl} Running deterministic analysis...")
                    await self._detail(state, "TESTER", "Check 1: Syntax validation (AST parse on all .py files)")
                    await self._detail(state, "TESTER", "Check 2: Template cross-reference (render_template → file exists?)")
                    await self._detail(state, "TESTER", "Check 3: Import consistency (sibling imports correct?)")
                    await self._detail(state, "TESTER", "Check 4: Route completeness (every @app.route has return?)")
                    await self._detail(state, "TESTER", "Check 5: Incomplete code detection (<50 chars = garbage)")
                    await self._detail(state, "TESTER", "Check 6: app.run() and __main__ guard present")
                    await self._detail(state, "TESTER", "Check 7: Form↔Route field cross-reference (HTML fields match Python?)")
                    await self._detail(state, "TESTER", "Check 8: Deprecated API detection (before_first_request etc.)")

                    issues = await asyncio.to_thread(tester.validate, state)

                    check_elapsed = _time.time() - t0

                    if state.validation_passed:
                        await self._emit(state, "TESTER", f"✅ {cl} All 8 deterministic checks PASSED [{check_elapsed:.1f}s]")
                        py_files = [f for f in state.generated_files if f.endswith('.py')]
                        html_files = [f for f in state.generated_files if f.endswith('.html')]
                        await self._detail(state, "TESTER", f"Validated: {len(py_files)} Python files, {len(html_files)} HTML templates")
                        deterministic_clean = True
                        break

                    await self._emit(state, "TESTER", f"⚠️ {cl} Found {len(issues)} issues:")
                    for iss in issues[:8]:
                        await self._sub(state, "TESTER", f"• {str(iss)[:180]}")
                        memory.record_error(str(iss)[:200])

                    # ── Smart fix routing ─────────────────────────
                    await self._emit(state, "BUILDER", f"▶ {cl} Fixing {len(issues)} issues (smart routing)...")
                    fixed = set()
                    for iss in issues:
                        fname = iss.split(":")[0].strip() if ":" in iss else ""

                        if "PLACEHOLDER CODE" in iss:
                            if fname and fname in state.generated_files and fname not in fixed:
                                await self._sub(state, "BUILDER", f"🚨 Placeholder detected in {fname} — replacing with real algorithms")
                                await self._detail(state, "BUILDER", f"Issue: {iss[:150]}")
                                fix_prompt = (
                                    f"{iss}\n\n"
                                    f"REWRITE this entire file with REAL WORKING LOGIC.\n"
                                    f"BANNED: hardcoded strings as results, comments saying 'placeholder' or 'TODO'.\n"
                                    f"REQUIRED: Use Python stdlib for real processing: re, difflib, collections.Counter, "
                                    f"string matching, text analysis, scoring algorithms.\n"
                                    f"Every route must compute a REAL result from the user's input data."
                                )
                                await self._run_with_heartbeat(state, "BUILDER", f"Rewriting {fname}", builder.fix_file, state, fname, fix_prompt)
                                fixed.add(fname)
                                memory.record_fix(fname, "Placeholder → real logic")
                                await self._detail(state, "BUILDER", f"✓ {fname} rewritten with real algorithms")

                        elif "FORM FIELD MISMATCH" in iss:
                            if fname and fname in state.generated_files and fname not in fixed:
                                tpl_match = re.search(r'form in (templates/[^\s]+)', iss)
                                tpl_name = tpl_match.group(1) if tpl_match else ""
                                await self._sub(state, "BUILDER", f"🔗 Form↔Route mismatch detected in {fname}")
                                await self._detail(state, "BUILDER", f"Strategy: Align Python route to match HTML form field names")
                                if tpl_name:
                                    await self._detail(state, "BUILDER", f"Reference template: {tpl_name}")
                                fix_prompt = (
                                    f"{iss}\n\nFIX: Change Python route to use request.form.get() with the EXACT field names "
                                    f"the HTML form sends. Do NOT change the form — change the Python code.\n"
                                    f"Use request.form.get('field', '') instead of request.form['field']."
                                )
                                if tpl_name and tpl_name in state.generated_files:
                                    fix_prompt += f"\n\nHTML FORM:\n{str(state.generated_files[tpl_name])[:2000]}"
                                await self._run_with_heartbeat(state, "BUILDER", f"Fixing {fname}", builder.fix_file, state, fname, fix_prompt)
                                fixed.add(fname)
                                memory.record_fix(fname, "Form field mismatch")
                                await self._detail(state, "BUILDER", f"✓ {fname} rewritten to match form fields")

                        elif "MISSING TEMPLATE" in iss:
                            tmatch = re.search(r"render_template\('([^']+)'\)", iss)
                            if tmatch:
                                tpl = f"templates/{tmatch.group(1)}"
                                if tpl not in fixed:
                                    await self._sub(state, "BUILDER", f"📄 Missing template detected: {tpl}")
                                    await self._detail(state, "BUILDER", f"Action: Generating new template with full product spec context")
                                    entry = {"filename": tpl, "purpose": f"Template for {fname}", "key_contents": f"Page for {tmatch.group(1)}"}
                                    await self._run_with_heartbeat(state, "BUILDER", f"Creating {tpl}", builder.build_file, state, entry)
                                    size = len(state.generated_files.get(tpl, ''))
                                    fixed.add(tpl)
                                    memory.record_fix(tpl, "Created missing template")
                                    await self._detail(state, "BUILDER", f"✓ {tpl} created ({size:,} chars)")

                        elif fname and fname in state.generated_files and fname not in fixed:
                            if not memory.was_already_fixed(fname, iss.split(":")[-1][:30] if ":" in iss else ""):
                                ctx = memory.get_context_for_builder()
                                await self._sub(state, "BUILDER", f"🔧 Fixing {fname}...")
                                await self._detail(state, "BUILDER", f"Issue: {iss[:120]}")
                                await self._detail(state, "BUILDER", f"SDLC memory: {len(memory.errors_seen)} prior errors, {len(memory.fixes_applied)} prior fixes injected as context")
                                fix_prompt = "\n".join(issues) + ("\n\nCONTEXT:\n" + ctx if ctx else "")
                                await self._run_with_heartbeat(state, "BUILDER", f"Fixing {fname}", builder.fix_file, state, fname, fix_prompt)
                                new_size = len(state.generated_files.get(fname, ''))
                                fixed.add(fname)
                                memory.record_fix(fname, f"Fixed: {iss[:80]}")
                                await self._detail(state, "BUILDER", f"✓ {fname} rewritten ({new_size:,} chars)")
                            else:
                                await self._detail(state, "BUILDER", f"⚠️ Skip: already attempted fix for {fname} with same error pattern")

                    if not fixed:
                        ctx = memory.get_context_for_builder()
                        await self._sub(state, "BUILDER", "No file-specific fix matched — applying catch-all fix to main.py")
                        await self._detail(state, "BUILDER", f"Injecting all {len(issues)} issues + full SDLC memory into fix prompt")
                        await self._run_with_heartbeat(state, "BUILDER", "Fixing main.py", builder.fix_file, state, "main.py", "\n".join(issues) + "\n\n" + ctx)
                        memory.record_fix("main.py", "Catch-all fix")

                    await self._sub(state, "BUILDER", f"Fix cycle complete: {len(fixed)} files modified. Re-running checks...")

                test_elapsed = _time.time() - t0
                memory.timings['deterministic'] = test_elapsed

                if not deterministic_clean:
                    await self._sub(state, "TESTER", f"⚠️ Some issues remain after {MAX_DETERMINISTIC_CYCLES} cycles — proceeding to sandbox [{test_elapsed:.1f}s]")

                # ── PHASE B: Sandbox runtime test ─────────────────
                t0 = _time.time()
                await self._emit(state, "TESTER", "▶ ═══ SANDBOX RUNTIME TEST ═══")
                await self._sub(state, "TESTER", "Creating isolated Python virtual environment...")
                self._save_project(state)

                saved_files = list(state.generated_files.keys())
                await self._detail(state, "TESTER", f"Saved {len(saved_files)} files to output/{state.project_dir}/")
                for sf in saved_files:
                    sz = len(str(state.generated_files[sf]))
                    await self._detail(state, "TESTER", f"  📄 {sf} ({sz:,} chars)")

                sandbox = Sandbox(state.project_dir)
                create_r = await asyncio.to_thread(sandbox.create)
                if not create_r["success"]:
                    await self._sub(state, "TESTER", f"⚠️ Sandbox failed: {create_r['message']}")
                    break
                await self._detail(state, "TESTER", f"Python venv created: {sandbox.python}")
                await self._sub(state, "TESTER", "✓ Sandbox ready")

                # Install deps
                await self._emit(state, "TESTER", "▶ Installing dependencies in sandbox...")
                req_content = state.generated_files.get("requirements.txt", "")
                await self._detail(state, "TESTER", f"requirements.txt: {req_content.strip()}")
                for dep_try in range(MAX_DEP_FIX):
                    inst = await asyncio.to_thread(sandbox.install_requirements)
                    if inst["success"]:
                        await self._sub(state, "TESTER", "✓ All dependencies installed successfully")
                        # Show what was installed
                        stdout = inst.get("stdout", "")
                        installed = [l for l in stdout.split("\n") if "Successfully installed" in l]
                        if installed:
                            await self._detail(state, "TESTER", installed[0][:150])
                        break
                    else:
                        err = inst.get("stderr", "")
                        await self._sub(state, "TESTER", f"⚠️ Dep install failed (attempt {dep_try+1}/{MAX_DEP_FIX}): {err[:150]}")
                        memory.record_error(f"pip: {err[:200]}")
                        await self._detail(state, "BUILDER", "Regenerating requirements.txt from import scan...")
                        state.generated_files["requirements.txt"] = builder._generate_requirements(state)
                        await self._detail(state, "BUILDER", f"New requirements: {state.generated_files['requirements.txt'].strip()}")
                        self._save_project(state)

                # Smoke test loop
                sandbox_passed = False
                for s_cycle in range(MAX_SANDBOX_CYCLES):
                    sl = f"[Runtime {s_cycle+1}/{MAX_SANDBOX_CYCLES}]"
                    await self._emit(state, "TESTER", f"▶ {sl} Executing main.py in sandbox...")
                    await self._detail(state, "TESTER", f"Command: {sandbox.python} -u main.py")
                    await self._detail(state, "TESTER", f"Timeout: 12s | Working dir: output/{state.project_dir}/")
                    await self._detail(state, "TESTER", "Monitoring for: Flask startup signal, crash traceback, or timeout")

                    run_r = await asyncio.to_thread(sandbox.run_file, "main.py", 12)
                    stdout = run_r.get("stdout", "")
                    stderr = run_r.get("stderr", "")

                    if stdout:
                        for line in stdout.strip().split("\n")[:8]:
                            await self._sub(state, "TESTER", f"stdout: {line[:150]}")

                    if not stderr or run_r.get("returncode", 0) == 0 or "Timed out" in stdout:
                        sandbox_elapsed = _time.time() - t0
                        memory.timings['sandbox'] = sandbox_elapsed
                        await self._emit(state, "TESTER", f"✅ {sl} Application starts successfully! [{sandbox_elapsed:.1f}s]")
                        if "Running on" in stdout:
                            await self._detail(state, "TESTER", "Flask development server confirmed running")
                        sandbox_passed = True
                        break

                    # Crashed
                    for line in stderr.strip().split("\n")[:6]:
                        await self._sub(state, "TESTER", f"stderr: {line[:150]}")
                    memory.record_error(stderr[:300])
                    memory.sandbox_crashes.append(stderr[:500])

                    if "ModuleNotFoundError" in stderr or "No module named" in stderr:
                        missing = ""
                        for el in stderr.split("\n"):
                            if "No module named" in el:
                                missing = el.split("No module named")[-1].strip().strip("'\"").split(".")[0]
                                break
                        await self._emit(state, "TESTER", f"🔍 Diagnosed: ModuleNotFoundError for '{missing}'")
                        await self._detail(state, "TESTER", "Root cause: Package not in requirements.txt or not installed in sandbox")
                        from agents.builder_agent import PYPI_MAP
                        req = state.generated_files.get("requirements.txt", "")
                        pypi = PYPI_MAP.get(missing.lower(), missing)
                        if pypi.split(">=")[0].lower() not in req.lower():
                            state.generated_files["requirements.txt"] = req.strip() + "\n" + pypi + "\n"
                            await self._detail(state, "BUILDER", f"Added '{pypi}' to requirements.txt")
                        self._save_project(state)
                        await self._detail(state, "TESTER", "Reinstalling dependencies with updated requirements...")
                        await asyncio.to_thread(sandbox.install_requirements)
                        memory.record_fix("requirements.txt", f"Added {pypi}")
                        await self._sub(state, "TESTER", f"✓ Fixed requirements — retrying smoke test...")
                        continue

                    # Other crash
                    crash_file = "main.py"
                    for el in stderr.split("\n"):
                        if "File \"" in el and state.project_dir in el:
                            try:
                                fp = el.split('File "')[1].split('"')[0]
                                for gf in state.generated_files:
                                    if gf in fp:
                                        crash_file = gf
                                        break
                            except Exception:
                                pass

                    ctx = memory.get_context_for_builder()
                    await self._emit(state, "BUILDER", f"▶ Fixing runtime crash in {crash_file}...")
                    await self._detail(state, "BUILDER", f"Crash type: {''.join(l for l in stderr.split(chr(10)) if 'Error' in l)[:150]}")
                    await self._detail(state, "BUILDER", f"SDLC memory: {len(memory.fixes_applied)} fixes attempted, {len(memory.sandbox_crashes)} crashes recorded")
                    await self._detail(state, "BUILDER", "Injecting full error context + crash traceback into fix prompt")
                    fix_prompt = f"RUNTIME CRASH:\n{stderr[:800]}\n\n{ctx}\n\nFix ALL issues."
                    await self._run_with_heartbeat(state, "BUILDER", f"Fixing {crash_file}", builder.fix_file, state, crash_file, fix_prompt)
                    new_size = len(state.generated_files.get(crash_file, ''))
                    self._save_project(state)
                    memory.record_fix(crash_file, f"Runtime crash: {stderr[:80]}")
                    await self._sub(state, "BUILDER", f"✓ {crash_file} rewritten ({new_size:,} chars) — re-testing...")

                # ── FUNCTIONAL TESTING + QA Review + PM Final Review ─────────────
                if sandbox_passed:
                    # FUNCTIONAL TESTS — real HTTP requests
                    func_tests = state.technical_contract.get("functional_tests", [])
                    if func_tests:
                        await self._emit(state, "TESTER", f"▶ ═══ FUNCTIONAL TESTING ({len(func_tests)} test cases) ═══")
                        await self._sub(state, "TESTER", "Starting app for live HTTP testing...")
                        func_issues = await asyncio.to_thread(tester.functional_test, state, sandbox)
                        if func_issues:
                            await self._emit(state, "TESTER", f"❌ {len(func_issues)} functional test(s) FAILED:")
                            for fi in func_issues:
                                await self._sub(state, "TESTER", f"• {str(fi)[:200]}")
                            # Auto-fix functional failures
                            if arch_cycle < MAX_ARCH_CYCLES - 1:
                                await self._emit(state, "BUILDER", "▶ Auto-fixing functional failures...")
                                fix_ctx = "\n".join(func_issues)
                                await self._run_with_heartbeat(
                                    state, "BUILDER", "Fixing functional failures",
                                    builder.fix_file, state, "main.py",
                                    f"FUNCTIONAL TEST FAILURES:\n{fix_ctx}\n\nFix ALL of these. The tests are run by HTTP requests to the live app."
                                )
                                self._save_project(state)
                                # Re-run functional tests
                                await self._sub(state, "TESTER", "Re-running functional tests after fix...")
                                func_issues2 = await asyncio.to_thread(tester.functional_test, state, sandbox)
                                if not func_issues2:
                                    await self._emit(state, "TESTER", "✅ All functional tests PASSED after fix!")
                                else:
                                    await self._emit(state, "TESTER", f"⚠️ {len(func_issues2)} tests still failing — proceeding")
                                    for fi in func_issues2[:3]:
                                        await self._detail(state, "TESTER", f"{str(fi)[:150]}")
                        else:
                            await self._emit(state, "TESTER", f"✅ All {len(func_tests)} functional tests PASSED")
                            for ft in func_tests:
                                await self._detail(state, "TESTER", f"✓ {ft.get('description','?')}: {ft.get('method','?')} {ft.get('route','?')} → OK")

                    # QA + PM
                    await self._emit(state, "TESTER", "▶ QA REVIEW + PM DELIVERY SIGN-OFF")
                    await self._sub(state, "TESTER", "QA Reviewer: holistic acceptance criteria check...")
                    qa_result = await asyncio.to_thread(tester.qa_review, state)
                    state.qa_review = qa_result
                    await self._detail(state, "TESTER", f"QA: {str(qa_result)[:200]}")

                    await self._sub(state, "TESTER", "Project Manager: final delivery review against done criteria...")
                    pm_review = await asyncio.to_thread(proj_mgr.final_review, state)
                    score = pm_review.get('score', 0)
                    sign_off = pm_review.get('sign_off', False)
                    emoji = "✅" if sign_off else "⚠️"
                    await self._emit(state, "TESTER", f"{emoji} PM Review: {score}/10 | Sign-off: {'APPROVED' if sign_off else 'NEEDS REWORK'}")
                    if pm_review.get('findings'):
                        for f in pm_review['findings'][:3]:
                            await self._detail(state, "TESTER", f"  PM note: {str(f)[:120]}")

                    # Gate: if PM rejects AND we have another arch cycle, trigger full rebuild
                    if not sign_off and score < 6 and arch_cycle < MAX_ARCH_CYCLES - 1:
                        await self._emit(state, "SYSTEM",
                            f"⚠️ PM REJECTED build (score {score}/10) — triggering redesign cycle")
                        state.validation_notes = (
                            f"PM REJECTED ({score}/10): " +
                            "; ".join(pm_review.get('findings', [])[:3])
                        )
                        sandbox_passed = False  # Force re-loop
                        break
                    break  # Either approved or no more cycles — ship what we have

                if arch_cycle < MAX_ARCH_CYCLES - 1:
                    await self._emit(state, "SYSTEM", f"⚠️ Sandbox failed after {MAX_SANDBOX_CYCLES} attempts — escalating to Architect")
                    await self._detail(state, "SYSTEM", f"SDLC Memory dump: {memory.summary()}")
                    state.validation_notes = f"Runtime failures:\n{memory.get_context_for_builder()}"

            # ══════════════════════════════════════════════════════
            # FINAL: Documentation + Save
            # ══════════════════════════════════════════════════════
            await self._emit(state, "TESTER", "▶ Generating documentation (template-based, no LLM)...")
            state.generated_files["README.md"] = self._generate_readme_fast(state)
            state.generated_files["GENESIS_REPORT.md"] = tester.generate_deployment_guide(state)
            # Regenerate SETUP.md now that we have the final file list + all answers
            state.generated_files["SETUP.md"] = builder._generate_setup_md(state)
            await self._detail(state, "TESTER", f"README.md: {len(state.generated_files['README.md']):,} chars")
            await self._detail(state, "TESTER", f"SETUP.md: {len(state.generated_files['SETUP.md']):,} chars")
            await self._detail(state, "TESTER", f"GENESIS_REPORT.md: {len(state.generated_files['GENESIS_REPORT.md']):,} chars")
            await self._emit(state, "TESTER", "✓ Documentation complete")

            await self._emit(state, "SYSTEM", "▶ Saving final prototype to disk...")
            self._save_project(state)
            total_size = sum(len(str(v)) for v in state.generated_files.values())
            await self._detail(state, "SYSTEM", f"Output: {len(state.generated_files)} files, {total_size:,} total chars")
            await self._detail(state, "SYSTEM", f"Location: output/{state.project_dir}/")

            await self._emit(state, "SYSTEM", "▶ Preparing sandbox for user testing...")
            sandbox = Sandbox(state.project_dir)
            if not sandbox.is_ready:
                await asyncio.to_thread(sandbox.create)
                await asyncio.to_thread(sandbox.install_requirements)
            await self._detail(state, "SYSTEM", f"Sandbox Python: {sandbox.python}")

            pipeline_elapsed = _time.time() - pipeline_start
            state.status = "success"
            state.validation_passed = sandbox_passed if 'sandbox_passed' in dir() else deterministic_clean

            # ── FINAL REPORT ──────────────────────────────────────
            await self._emit(state, "SYSTEM", "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
            await self._emit(state, "SYSTEM", f"🎉 PROTOTYPE READY: {state.project_name}")
            await self._emit(state, "SYSTEM", f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
            await self._sub(state, "SYSTEM", f"📁 Location: output/{state.project_dir}/")
            await self._sub(state, "SYSTEM", f"📊 Gap Score: {state.gap_score}/10 | Files: {len(state.generated_files)} | Size: {total_size:,} chars")
            await self._sub(state, "SYSTEM", f"🧪 Sandbox: Ready | Validation: {'PASSED' if state.validation_passed else 'PARTIAL'}")
            await self._sub(state, "SYSTEM", f"⏱️ Total pipeline time: {pipeline_elapsed:.1f}s")

            # Timing breakdown
            await self._sub(state, "SYSTEM", "⏱️ Stage breakdown:")
            for stage, secs in memory.timings.items():
                await self._detail(state, "SYSTEM", f"{stage}: {secs:.1f}s")
            await self._sub(state, "SYSTEM", f"🔧 SDLC: {memory.cycle_count+1} arch cycles, {len(memory.fixes_applied)} fixes, {len(memory.sandbox_crashes)} crashes recovered")
            await self._emit(state, "SYSTEM", f"▶ Click 'Run' in History tab to test the prototype")
            await self._emit(state, "SYSTEM", "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

        except Exception as e:
            pipeline_elapsed = _time.time() - pipeline_start
            state.status = "failed"
            await self._emit(state, "SYSTEM", f"❌ Pipeline failed after {pipeline_elapsed:.1f}s: {str(e)}")
            import traceback
            await self._emit(state, "SYSTEM", f"Traceback: {traceback.format_exc()[-500:]}")
            raise

    # ══════════════════════════════════════════════════════════════
    # HELPERS
    # ══════════════════════════════════════════════════════════════

    def _generate_readme_fast(self, state):
        fp = state.file_plan if isinstance(state.file_plan, list) else []
        files = "\n".join(f"- `{f.get('filename','?')}` — {f.get('purpose','?')}" for f in fp)
        reqs = state.key_requirements if isinstance(state.key_requirements, list) else []
        feats = "\n".join(f"- {str(r)}" for r in reqs[:8])
        run_cmd = "python main.py\n# Open http://localhost:5000" if str(state.prototype_type) == "web_app" else "python main.py"
        return f"""# {state.project_name}

> {str(state.solution_concept or state.problem_title)}

## Problem
{str(state.problem_description or state.problem_title)}

**Target Users:** {str(state.target_users or 'General users')}
**Gap Score:** {state.gap_score}/10

## Features
{feats or '- Core functionality'}

## Quick Start
```bash
cd {state.project_dir or state.project_name}
pip install -r requirements.txt
{run_cmd}
```

## Tech Stack
{str(state.tech_stack or 'Python')}

## Files
{files}

## License
MIT — Generated by GENESIS v2
"""

    def _save_project(self, state):
        if not state.project_dir:
            state.project_dir = f"{state.project_name}_{state.run_id}"
        d = OUTPUT_BASE / state.project_dir
        d.mkdir(parents=True, exist_ok=True)
        for fp, content in state.generated_files.items():
            p = d / fp
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(content), encoding="utf-8")
        manifest = {
            "run_id": state.run_id, "created_at": state.started_at,
            "problem": state.problem_title, "problem_domain": str(state.problem_domain or ""),
            "problem_source": str(state.problem_source or ""),
            "gap_score": state.gap_score, "gap_summary": str(state.gap_summary or "")[:200],
            "solution_concept": str(state.solution_concept or ""),
            "project": state.project_name, "prototype_type": str(state.prototype_type or ""),
            "tech_stack": str(state.tech_stack or ""), "dir": state.project_dir,
            "files": list(state.generated_files.keys()),
            "validation_passed": state.validation_passed,
            "target_users": str(state.target_users or "")[:200],
        }
        (d / "genesis_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        state.output_path = str(d.resolve())
