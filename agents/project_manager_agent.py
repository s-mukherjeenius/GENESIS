# GENESIS — Project Manager Agent
# Owns the HOW and the WHEN.
# Translates architecture into a dependency-ordered sprint plan,
# assigns each file to the right specialist sub-agent,
# and performs the final delivery review against PM's done criteria.

import json
from core.llm import query_llm_json, query_llm
from core.state import PipelineState


class ProjectManagerAgent:
    """
    Senior Project Manager / Scrum Master hybrid.
    - Produces a dependency-ordered build plan (who builds what, in what order)
    - Assigns specialist roles to each file
    - Reviews final build against acceptance criteria
    """

    def plan_sprint(self, state: PipelineState):
        """
        Called AFTER architecture is designed.
        Produces sprint_plan (ordered build tasks) and build_assignments (file → role).
        """
        file_plan   = state.file_plan if isinstance(state.file_plan, list) else []
        ptype       = str(state.prototype_type or "web_app")
        stack       = str(state.tech_stack or "")
        vision      = str(state.product_vision or state.solution_concept or "")
        stories     = state.user_stories if isinstance(state.user_stories, list) else []
        criteria    = state.acceptance_criteria if isinstance(state.acceptance_criteria, list) else []
        contract    = state.technical_contract

        files_str = "\n".join(
            f"  - {f.get('filename')}: {f.get('purpose','')}"
            for f in file_plan
        )

        # Lightweight contract summary to keep prompt small
        ep_names = list(contract.get("api_endpoints", {}).keys())[:5] if contract else []
        id_names = list(contract.get("html_element_ids", {}).keys())[:5] if contract else []
        contract_str = f"Endpoints: {ep_names}  |  HTML IDs: {id_names}" if (ep_names or id_names) else "(not yet available)"

        stories_str = "\n".join(
            f"  {s.get('id','')}: {s.get('role','')} wants to {s.get('want','')}"
            for s in stories[:5]
        ) if stories else "  (see product vision)"

        prompt = f"""You are a senior Project Manager planning a software sprint.

PRODUCT VISION: {vision}
PROTOTYPE TYPE: {ptype}
TECH STACK: {stack}

FILES TO BUILD:
{files_str}

TECHNICAL CONTRACT (IDs, routes, schema):
{contract_str}

USER STORIES:
{stories_str}

YOUR TASK: Create a build plan that ensures dependencies are respected.
For a Flask web app the correct order is ALWAYS:
  1. Python backend first (routes define what data flows; templates reference route URLs)
  2. HTML templates second (use route URLs from Python; define element IDs per contract)
  3. CSS third (styles classes already defined in HTML)
  4. JavaScript last (queries IDs from HTML; calls routes from Python)
  5. Config/data files (manifest.json, requirements.txt, etc.) at any point
  6. Documentation last

For a Chrome extension:
  1. manifest.json first
  2. background.js (service worker — no DOM)
  3. content.js (page-injected)
  4. popup.html + popup.js together
  5. CSS last

Assign each file to the appropriate specialist:
  - "backend_engineer"    → Python files (.py) with business logic, routes, DB
  - "frontend_engineer"   → HTML templates (.html) — structure, Jinja templating
  - "ui_engineer"         → CSS files (.css) — styling and layout
  - "integration_engineer"→ JavaScript files (.js) — API calls, DOM manipulation
  - "extension_engineer"  → Chrome extension files (manifest.json, background.js, content.js)
  - "devops_engineer"     → requirements.txt, Dockerfile, config files
  - "tech_writer"         → .md documentation files

Respond ONLY with JSON:
{{
  "sprint_plan": [
    {{
      "order": 1,
      "filename": "main.py",
      "role": "backend_engineer",
      "depends_on": [],
      "build_note": "Build all Flask routes first. Define exact response shapes matching the contract."
    }},
    {{
      "order": 2,
      "filename": "templates/index.html",
      "role": "frontend_engineer",
      "depends_on": ["main.py"],
      "build_note": "Reference routes from main.py. Use EXACT element IDs from technical contract."
    }}
  ],
  "critical_path": ["main.py", "templates/index.html", "static/js/script.js"],
  "risk_notes": "Any build risks or things to watch out for"
}}
"""
        result = query_llm_json(prompt)

        if result.get("parse_error") or not result.get("sprint_plan"):
            # Fallback: generate a sensible default order
            state.sprint_plan = self._default_sprint_plan(file_plan)
            state.build_assignments = self._default_assignments(file_plan)
            return

        state.sprint_plan = result.get("sprint_plan", [])

        # Build assignments map: filename → role
        assignments = {}
        for task in state.sprint_plan:
            fname = task.get("filename", "")
            role  = task.get("role", "backend_engineer")
            if fname:
                assignments[fname] = role
        state.build_assignments = assignments

    def final_review(self, state: PipelineState) -> dict:
        """
        Called AFTER build + tester pass.
        Reviews generated files against PM's delivery checklist.
        Returns: {"passed": bool, "score": 0-10, "findings": [...], "sign_off": bool}
        """
        criteria     = state.delivery_checklist if isinstance(state.delivery_checklist, list) else []
        stories      = state.user_stories if isinstance(state.user_stories, list) else []
        files        = state.generated_files
        contract     = state.technical_contract
        violations   = state.contract_violations

        if not criteria:
            return {"passed": True, "score": 8, "findings": [], "sign_off": True}

        # Build a summary of what was built
        built_summary = []
        for fname, content in files.items():
            c = str(content)
            built_summary.append(f"  {fname}: {len(c):,} chars")
        built_str = "\n".join(built_summary)

        # Check contract violations
        violation_str = "\n".join(f"  - {v}" for v in violations[:5]) if violations else "  None"

        criteria_str = "\n".join(f"  {i+1}. {c}" for i, c in enumerate(criteria))

        # Lightweight file snippets — just enough for PM to verify delivery
        main_snippet = str(files.get("main.py", ""))[:600]
        html_snippet = ""
        for fname, content in files.items():
            if fname.endswith(".html") and "index" in fname:
                html_snippet = str(content)[:400]
                break
        js_snippet = ""  # Skip JS — PM focuses on routes and HTML structure

        prompt = f"""You are a senior Project Manager doing a final delivery review.

DELIVERY CHECKLIST (these must ALL be met before sign-off):
{criteria_str}

CONTRACT VIOLATIONS FOUND BY TESTER:
{violation_str}

FILES BUILT:
{built_str}

KEY FILE SAMPLES:
--- main.py (first 1000 chars) ---
{main_snippet}

--- HTML template (first 800 chars) ---
{html_snippet}

--- JavaScript (first 600 chars) ---
{js_snippet}

Review each checklist item and determine if the built product satisfies it.
Be strict — if you can't confirm it from the code, mark it as uncertain.

Respond ONLY with JSON:
{{
  "checklist_review": [
    {{"criterion": "Application starts with python main.py", "status": "PASS", "evidence": "app.run() present in main.py"}},
    {{"criterion": "Core feature works end-to-end", "status": "PASS", "evidence": "calculate() route with eval() logic present"}},
    {{"criterion": "History saved to SQLite", "status": "UNCERTAIN", "evidence": "DB init present but history endpoint not confirmed"}}
  ],
  "score": 8,
  "findings": ["One important issue found", "Another item to watch"],
  "sign_off": true,
  "sign_off_note": "Product meets MVP definition. Minor issues noted for v2."
}}

Be decisive. If score >= 7 and no MUST-have criteria failed, sign_off should be true.
"""
        result = query_llm_json(prompt)

        if result.get("parse_error"):
            # If we can't review, default to pass if tester passed
            return {
                "passed": state.validation_passed,
                "score": 7 if state.validation_passed else 4,
                "findings": [],
                "sign_off": state.validation_passed,
            }

        score   = float(result.get("score", 7))
        sign_off = result.get("sign_off", score >= 7)
        findings = result.get("findings", [])

        # Store PM review notes
        checklist = result.get("checklist_review", [])
        failed = [c for c in checklist if c.get("status") == "FAIL"]
        uncertain = [c for c in checklist if c.get("status") == "UNCERTAIN"]

        notes_parts = []
        if failed:
            notes_parts.append("FAILED CRITERIA:\n" + "\n".join(f"  - {c['criterion']}: {c.get('evidence','')}" for c in failed))
        if uncertain:
            notes_parts.append("UNCERTAIN:\n" + "\n".join(f"  - {c['criterion']}" for c in uncertain))
        if findings:
            notes_parts.append("FINDINGS:\n" + "\n".join(f"  - {f}" for f in findings))

        state.pm_review_notes = "\n\n".join(notes_parts) if notes_parts else "All criteria reviewed — delivery approved."

        return {
            "passed": sign_off,
            "score": score,
            "findings": findings,
            "sign_off": sign_off,
        }

    # ── Private helpers ─────────────────────────────────────────────

    def _default_sprint_plan(self, file_plan: list) -> list:
        """Fallback: order files by type (py → html → css → js → rest)."""
        TYPE_ORDER = {
            ".py": 1, ".html": 2, ".htm": 2,
            ".css": 3, ".js": 4, ".json": 5,
            ".md": 9, ".txt": 9,
        }
        sorted_files = sorted(
            file_plan,
            key=lambda f: TYPE_ORDER.get(
                "." + f.get("filename", "").rsplit(".", 1)[-1].lower(), 6
            )
        )
        plan = []
        for i, f in enumerate(sorted_files, 1):
            fname = f.get("filename", "")
            plan.append({
                "order": i,
                "filename": fname,
                "role": self._assign_role(fname),
                "depends_on": [],
                "build_note": f.get("purpose", ""),
            })
        return plan

    def _default_assignments(self, file_plan: list) -> dict:
        return {f.get("filename", ""): self._assign_role(f.get("filename", "")) for f in file_plan}

    def _assign_role(self, filename: str) -> str:
        fn = filename.lower()
        if fn.endswith(".py"):
            return "backend_engineer"
        elif fn.endswith((".html", ".htm")):
            return "frontend_engineer"
        elif fn.endswith(".css"):
            return "ui_engineer"
        elif fn.endswith(".js"):
            return "integration_engineer"
        elif "manifest" in fn and fn.endswith(".json"):
            return "extension_engineer"
        elif fn.endswith(".md") or fn.endswith(".txt"):
            return "tech_writer"
        else:
            return "devops_engineer"
