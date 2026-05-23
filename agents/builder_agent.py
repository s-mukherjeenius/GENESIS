# GENESIS — Builder Agent v5 (Sub-Agent Architecture)
# Four specialist sub-agents, each receiving the Technical Contract.
# Context sharing: every sub-agent sees ALL previously built files + the contract.
# Build order enforced by Project Manager sprint plan.

import json
from core.llm import query_llm
from core.state import PipelineState
from agents.architect_agent import get_domain_rules

# ── Standard library modules (never installable via pip) ──────────
STDLIB = {
    "os","sys","json","csv","re","math","datetime","time","pathlib","shutil",
    "sqlite3","hashlib","uuid","collections","functools","itertools","logging",
    "argparse","io","copy","typing","dataclasses","enum","abc","contextlib",
    "textwrap","unittest","http","urllib","email","html","xml","ast","string",
    "subprocess","threading","multiprocessing","socket","struct","base64",
    "secrets","hmac","tempfile","glob","random","statistics","decimal",
    "fractions","operator","pprint","traceback","warnings","importlib",
    "webbrowser","zipfile","gzip","tarfile","configparser","signal",
    "pickle","shelve","dbm","platform","sysconfig","venv",
}

PYPI_MAP = {
    "flask":"Flask>=3.0", "flask_cors":"flask-cors",
    "jinja2":"Jinja2", "sqlalchemy":"SQLAlchemy>=2.0",
    "requests":"requests>=2.31", "httpx":"httpx",
    "click":"click>=8.0", "rich":"rich",
    "bs4":"beautifulsoup4", "lxml":"lxml",
    "PIL":"Pillow>=10.0", "pillow":"Pillow>=10.0",
    "pytesseract":"pytesseract",
    "pandas":"pandas>=2.0", "numpy":"numpy",
    "openpyxl":"openpyxl", "yaml":"PyYAML", "pyyaml":"PyYAML",
    "dotenv":"python-dotenv", "werkzeug":"Werkzeug",
    "markdown":"Markdown", "pytest":"pytest",
    "ollama":"ollama", "sklearn":"scikit-learn",
    "cv2":"opencv-python", "matplotlib":"matplotlib",
    "plotly":"plotly", "fastapi":"fastapi", "uvicorn":"uvicorn",
    "pydantic":"pydantic", "bcrypt":"bcrypt", "jwt":"PyJWT",
    "qrcode":"qrcode", "reportlab":"reportlab", "chardet":"chardet",
    "tqdm":"tqdm", "colorama":"colorama", "tabulate":"tabulate",
    "wtforms":"WTForms", "flask_wtf":"Flask-WTF",
    "flask_login":"Flask-Login", "flask_sqlalchemy":"Flask-SQLAlchemy",
    "websockets":"websockets", "aiohttp":"aiohttp",
    "passlib":"passlib", "itsdangerous":"itsdangerous",
    "duckduckgo_search":"duckduckgo-search",
    "schedule":"schedule", "pynput":"pynput",
}


# ══════════════════════════════════════════════════════════════════════
# CONTEXT BUILDER — shared by all sub-agents
# ══════════════════════════════════════════════════════════════════════

def build_shared_context(state: PipelineState) -> str:
    """
    The master context document injected into EVERY sub-agent prompt.
    Contains product spec, technical contract, and all previously built files.
    This is what ensures IDs/routes/classes stay consistent across files.
    """
    reqs     = state.key_requirements if isinstance(state.key_requirements, list) else []
    cons     = state.constraints if isinstance(state.constraints, list) else []
    stories  = state.user_stories if isinstance(state.user_stories, list) else []
    criteria = state.acceptance_criteria if isinstance(state.acceptance_criteria, list) else []
    contract = state.technical_contract if isinstance(state.technical_contract, dict) else {}

    reqs_str  = "\n".join(f"  {i+1}. {r}" for i, r in enumerate(reqs)) or "  (none)"
    cons_str  = "\n".join(f"  - {c}" for c in cons) or "  (none)"
    stories_str = "\n".join(
        f"  {s.get('id','')}: {s.get('role','')} wants to {s.get('want','')}"
        for s in stories[:5]
    ) or "  (see product vision)"
    criteria_str = "\n".join(f"  ✓ {c}" for c in criteria[:8]) or "  (none)"

    # Format contract for readability
    contract_str = ""
    if contract:
        parts = []

        endpoints = contract.get("api_endpoints", {})
        if endpoints:
            ep_lines = []
            for route, info in endpoints.items():
                req_f  = info.get("request_fields", [])
                res_f  = info.get("response_fields", [])
                shape  = info.get("response_shape", {})
                ep_lines.append(
                    f"    {route}\n"
                    f"      request_fields: {req_f}\n"
                    f"      response_fields: {res_f}\n"
                    f"      response_shape: {json.dumps(shape)}"
                )
            parts.append("  API ENDPOINTS:\n" + "\n".join(ep_lines))

        html_ids = contract.get("html_element_ids", {})
        if html_ids:
            id_lines = [f"    #{k} ({v.get('tag','?')}): {v.get('purpose','')}" for k, v in html_ids.items()]
            parts.append("  HTML ELEMENT IDs (MUST exist in templates, MUST be referenced by JS):\n" + "\n".join(id_lines))

        css_cls = contract.get("css_classes", {})
        if css_cls:
            cls_lines = [f"    .{k}: {v}" for k, v in css_cls.items()]
            parts.append("  CSS CLASSES (MUST exist in CSS file, MUST be applied in HTML):\n" + "\n".join(cls_lines))

        db_tables = contract.get("db_tables", {})
        if db_tables:
            tbl_lines = [f"    {t}: {cols}" for t, cols in db_tables.items()]
            parts.append("  DB TABLES:\n" + "\n".join(tbl_lines))

        jinja_vars = contract.get("jinja_variables", {})
        if jinja_vars:
            jv_lines = [f"    {tpl}: {vars_}" for tpl, vars_ in jinja_vars.items()]
            parts.append("  JINJA TEMPLATE VARIABLES:\n" + "\n".join(jv_lines))

        js_calls = contract.get("js_api_calls", {})
        if js_calls:
            jc_lines = [f"    {fn}: {desc}" for fn, desc in js_calls.items()]
            parts.append("  JS API CALLS:\n" + "\n".join(jc_lines))

        if parts:
            raw = "\n\n".join(parts)
            # Cap contract at 2000 chars to avoid context overflow
            if len(raw) > 2000:
                raw = raw[:2000] + "\n  ... (contract truncated for context budget)"
            contract_str = "TECHNICAL CONTRACT (ALL agents must conform to this):\n" + raw

    # Previously built files context — STRICTLY CAPPED to prevent context overflow
    # Total budget: ~6000 chars across all files
    TOTAL_CONTEXT_BUDGET = 6000
    PER_FILE_MAX         = 1200  # max chars per file snippet
    built_parts = []
    budget_used = 0
    for fname, content in state.generated_files.items():
        if budget_used >= TOTAL_CONTEXT_BUDGET:
            built_parts.append(f"=== ... {len(state.generated_files) - len(built_parts)} more files (budget exceeded) ===")
            break
        c = str(content)
        if fname.endswith(".md") or fname == "requirements.txt":
            snippet = c[:200]  # Very short for docs/requirements
            built_parts.append(f"=== {fname} ===\n{snippet}")
            budget_used += len(snippet)
            continue
        # For code files: show routes/IDs/classes summary, not full code
        lines = c.split("\n")
        if len(c) <= PER_FILE_MAX:
            snippet = c
        else:
            # Show first 30 lines (imports + key definitions) + last 5 lines
            head = "\n".join(lines[:30])
            tail = "\n".join(lines[-5:])
            snippet = f"{head}\n... ({len(lines)} total lines) ...\n{tail}"
        snippet = snippet[:PER_FILE_MAX]
        built_parts.append(f"=== {fname} ===\n{snippet}")
        budget_used += len(snippet)

    built_str = "\n\n".join(built_parts) if built_parts else "(No files built yet — you are first)"

    return f"""╔═══════════════════════════════════════════════════════════╗
║  GENESIS SHARED CONTEXT — READ THIS BEFORE WRITING CODE  ║
╚═══════════════════════════════════════════════════════════╝

PRODUCT VISION:
  {state.product_vision or state.solution_concept or state.problem_title}

PROBLEM TO SOLVE:
  {state.problem_title}
  {str(state.problem_description or '')[:250]}

USER PAIN:
  {str(state.problem_user_pain or '')[:200]}

TARGET USERS:
  {str(state.target_users or 'General users')[:200]}

FUNCTIONAL REQUIREMENTS (implement ALL of these):
{reqs_str}

ACCEPTANCE CRITERIA (the product must pass ALL of these):
{criteria_str}

USER STORIES:
{stories_str}

CONSTRAINTS:
{cons_str}

TECHNICAL DESIGN:
  Type: {state.prototype_type}
  Stack: {state.tech_stack}
  Architecture: {str(state.architecture_plan or '')[:300]}

{contract_str}

═══ PREVIOUSLY BUILT FILES (your code MUST be consistent with these) ═══
{built_str}
═══ END CONTEXT ═══"""


# ══════════════════════════════════════════════════════════════════════
# BUILDER AGENT — orchestrates all sub-agents
# ══════════════════════════════════════════════════════════════════════

class BuilderAgent:
    """
    Orchestrates specialist sub-agents based on file type and sprint plan.
    Each sub-agent gets the full shared context including the technical contract.
    """

    def build_file(self, state: PipelineState, file_entry: dict):
        filename     = file_entry.get("filename", "unknown")
        purpose      = file_entry.get("purpose", "")
        key_contents = file_entry.get("key_contents", "")
        role         = state.build_assignments.get(filename, self._infer_role(filename))

        # ── Deterministic generators (no LLM needed) ──────────────
        if filename == "requirements.txt":
            state.generated_files[filename] = self._generate_requirements(state)
            return
        if filename in ("SETUP.md", "README.md"):
            state.generated_files[filename] = self._generate_setup_md(state)
            return

        # ── Build shared context ───────────────────────────────────
        ctx = build_shared_context(state)

        # ── Route to specialist sub-agent ─────────────────────────
        if role == "backend_engineer" or filename.endswith(".py"):
            code = BackendEngineer().build(ctx, filename, purpose, key_contents, state)
        elif role == "frontend_engineer" or filename.endswith((".html", ".htm")):
            code = FrontendEngineer().build(ctx, filename, purpose, key_contents, state)
        elif role == "ui_engineer" or filename.endswith(".css"):
            code = UIEngineer().build(ctx, filename, purpose, key_contents, state)
        elif role == "integration_engineer" or filename.endswith(".js"):
            code = IntegrationEngineer().build(ctx, filename, purpose, key_contents, state)
        elif role == "extension_engineer" or ("manifest" in filename and filename.endswith(".json")):
            code = ExtensionEngineer().build(ctx, filename, purpose, key_contents, state)
        elif filename.endswith(".json"):
            code = IntegrationEngineer().build_json(ctx, filename, purpose, key_contents)
        else:
            code = BackendEngineer().build(ctx, filename, purpose, key_contents, state)

        code = self._strip_fences(code)
        if code.startswith("ERROR:") or "LLM call failed" in code:
            raise RuntimeError(f"Sub-agent failed to generate {filename}: {code[:200]}")

        state.generated_files[filename] = code

        # Regenerate requirements after any Python file is added
        if filename.endswith(".py"):
            state.generated_files["requirements.txt"] = self._generate_requirements(state)

    def fix_file(self, state: PipelineState, filename: str, issues: str):
        """Called by supervisor when a file has validation errors."""
        if filename == "requirements.txt":
            state.generated_files[filename] = self._generate_requirements(state)
            return

        code = state.generated_files.get(filename, "")
        if not code:
            return

        ctx  = build_shared_context(state)
        role = state.build_assignments.get(filename, self._infer_role(filename))

        # Give the fix to the same specialist who built it
        if role == "backend_engineer" or filename.endswith(".py"):
            fixed = BackendEngineer().fix(ctx, filename, code, issues)
        elif role == "frontend_engineer" or filename.endswith((".html", ".htm")):
            fixed = FrontendEngineer().fix(ctx, filename, code, issues)
        elif role == "ui_engineer" or filename.endswith(".css"):
            fixed = UIEngineer().fix(ctx, filename, code, issues)
        elif role == "integration_engineer" or filename.endswith(".js"):
            fixed = IntegrationEngineer().fix(ctx, filename, code, issues)
        else:
            fixed = BackendEngineer().fix(ctx, filename, code, issues)

        fixed = self._strip_fences(fixed)
        if fixed and not fixed.startswith("ERROR:") and "LLM call failed" not in fixed:
            state.generated_files[filename] = fixed
            if filename.endswith(".py"):
                state.generated_files["requirements.txt"] = self._generate_requirements(state)

    # ── Helpers ─────────────────────────────────────────────────────

    def _infer_role(self, filename: str) -> str:
        fn = filename.lower()
        if fn.endswith(".py"):            return "backend_engineer"
        if fn.endswith((".html",".htm")): return "frontend_engineer"
        if fn.endswith(".css"):           return "ui_engineer"
        if fn.endswith(".js"):            return "integration_engineer"
        if "manifest" in fn:              return "extension_engineer"
        return "backend_engineer"

    def _strip_fences(self, code: str) -> str:
        code = str(code).strip()
        if code.startswith("```"):
            lines = code.split("\n")
            start, end = 1, len(lines)
            for i in range(len(lines) - 1, 0, -1):
                if lines[i].strip().startswith("```"):
                    end = i
                    break
            code = "\n".join(lines[start:end])
        return code.strip()

    def _generate_requirements(self, state: PipelineState) -> str:
        imports_found  = set()
        sibling_mods   = set()
        for fname in state.generated_files:
            if fname.endswith(".py"):
                mod = fname.replace("/","_").replace("\\","_").replace(".py","")
                sibling_mods.add(mod)
                sibling_mods.add(mod.split("_")[-1])

        for fname, code in state.generated_files.items():
            if not fname.endswith(".py"):
                continue
            for line in str(code).split("\n"):
                line = line.strip()
                if line.startswith("#"):
                    continue
                if line.startswith("import "):
                    for part in line[7:].split(","):
                        mod = part.strip().split(".")[0].split(" ")[0]
                        if mod and mod not in STDLIB and mod not in sibling_mods:
                            imports_found.add(mod)
                elif line.startswith("from "):
                    parts = line.split()
                    if len(parts) >= 2:
                        mod = parts[1].split(".")[0]
                        if mod and mod not in STDLIB and mod not in sibling_mods:
                            imports_found.add(mod)

        packages, seen = [], set()
        for imp in sorted(imports_found):
            pypi = PYPI_MAP.get(imp.lower().replace("-","_"), "")
            if pypi:
                base = pypi.split(">=")[0].split("==")[0].lower()
                if base not in seen:
                    packages.append(pypi)
                    seen.add(base)
            elif imp not in seen and imp:
                packages.append(imp)
                seen.add(imp)

        return ("\n".join(packages) + "\n") if packages else "# No external dependencies\n"

    def _generate_setup_md(self, state: PipelineState) -> str:
        ptype        = str(state.prototype_type or "web_app")
        project      = str(state.project_name or "app")
        setup_hints  = str(state.user_setup_instructions or "")
        has_python   = any(f.endswith(".py") for f in state.generated_files)
        has_extension = any(f == "manifest.json" for f in state.generated_files)
        criteria     = state.delivery_checklist if isinstance(state.delivery_checklist, list) else []

        lines = [
            f"# {project} — Setup & Run Guide",
            "",
            f"> {state.product_vision or state.solution_concept or state.problem_title}",
            "",
            f"**Generated by GENESIS v2** | Problem: {state.problem_title}",
            "",
        ]

        if has_python:
            lines += ["## Prerequisites", "", "- Python 3.9+ ([download](https://python.org/downloads))", "- pip (bundled with Python)", ""]
        if has_extension:
            lines += ["- Google Chrome browser", ""]

        if has_python:
            lines += ["## Install", "", "```bash", f"cd output/{state.project_dir or project}", "pip install -r requirements.txt", "```", ""]

        answers = state.setup_answers if isinstance(state.setup_answers, dict) else {}
        if any(v for v in answers.values()):
            lines += ["## Environment Variables", "", "Create a `.env` file:", "", "```"]
            for k, v in answers.items():
                if v and "key" in k.lower():
                    lines.append(f"{k.upper()}=your_value_here")
            lines += ["```", ""]

        lines += ["## How to Run", ""]
        if ptype == "chrome_extension" or has_extension:
            lines += [
                "### Load Extension in Chrome",
                "1. Go to `chrome://extensions`",
                "2. Enable **Developer Mode**",
                "3. Click **Load unpacked**",
                f"4. Select: `output/{state.project_dir or project}/`",
                "5. Extension appears in toolbar",
            ]
            if has_python:
                lines += ["", "### Start companion backend:", "```bash", "python main.py", "```", "Backend: http://127.0.0.1:5000"]
        elif ptype in ("web_app", "dashboard"):
            lines += ["```bash", "python main.py", "```", "", "Open: **http://127.0.0.1:5000**"]
        elif ptype == "cli_tool":
            lines += ["```bash", "python main.py --help", "```"]
        else:
            lines += ["```bash", "python main.py", "```"]

        if criteria:
            lines += ["", "## Definition of Done", ""]
            for c in criteria:
                lines.append(f"- [ ] {c}")

        if setup_hints.strip():
            lines += ["", "## Additional Notes", ""] + [l for l in setup_hints.strip().split("\n") if l.strip()]

        lines += ["", "---", "*Generated by GENESIS v2*"]
        return "\n".join(lines) + "\n"


# ══════════════════════════════════════════════════════════════════════
# SUB-AGENT: Backend Engineer
# ══════════════════════════════════════════════════════════════════════

class BackendEngineer:
    """
    Specialises in Python backend code.
    Expertise: Flask routes, SQLite CRUD, business logic, data processing.
    Owns: API contracts, response shapes, database schema.
    """

    SYSTEM = """You are a senior Python/Flask backend engineer with 10+ years experience.
You write clean, production-quality Python. You never use placeholders, stubs, or TODO comments.
You implement REAL algorithms — if a feature needs text analysis, you use regex/difflib/Counter.
You never hardcode fake responses. You always return the exact response shape in the contract.
"""

    def build(self, ctx: str, filename: str, purpose: str, key_contents: str, state: PipelineState) -> str:
        # Inject domain-specific rules
        domain_rules = get_domain_rules(
            str(state.problem_title or ""),
            str(state.problem_description or "")
        )
        domain_injection = ""
        if domain_rules.get("backend_rules"):
            domain_injection = f"\n⚠️ DOMAIN-SPECIFIC RULES (MANDATORY — failure to follow = broken product):\n{domain_rules['backend_rules']}\n"

        prompt = f"""{self.SYSTEM}

{ctx}

═══ YOUR TASK ═══
You are the Backend Engineer. Build: {filename}
Purpose: {purpose}
Spec: {key_contents}
{domain_injection}
BACKEND ENGINEER RULES — NON-NEGOTIABLE:
1. Implement EVERY route listed in the API ENDPOINTS section of the technical contract
2. Every route that returns JSON must return EXACTLY the fields listed in response_fields
3. Create ALL database tables listed in db_tables on app startup (auto-migration)
4. Use safe eval patterns for any user-submitted code/expressions
5. Use sqlite3 stdlib — NO SQLAlchemy, NO ORM
6. All routes: request.json.get() for JSON requests, request.form.get() for form submissions
7. NO @app.before_first_request (Flask 3 removed it) — use: with app.app_context(): init_db()
8. app.run(host="0.0.0.0", port=5000, debug=True) inside if __name__ == "__main__"
9. Print startup message: print(f"Server running at http://127.0.0.1:5000")
10. Every function must have complete, working logic — NO pass, NO raise NotImplementedError

❗ CRITICAL RULE — THE MOST COMMON MISTAKE:
  The GET / route MUST serve the HTML UI:
  @app.route('/')
  def index():
      return render_template('index.html')  # ← THIS. NOT a string.
  from flask import render_template  # ← MUST be imported at the top

  BANNED (will be caught by functional tests and flagged as CRITICAL):
  ✗ return 'Scientific Calculator'   ← WRONG — returns plain text, UI never shown
  ✗ return 'Hello World'             ← WRONG
  ✗ return jsonify({{}})              ← WRONG for the index route
  ✓ return render_template('index.html')  ← CORRECT

BANNED PATTERNS (will cause contract violations):
  ✗ return jsonify({{"result": "Your result is ready"}})  ← placeholder
  ✗ result = "Processed"  ← placeholder
  ✗ # TODO: implement this  ← stub
  ✓ result = evaluate_expression(expression)  ← real logic

Output ONLY raw Python code. No markdown fences."""
        return query_llm(prompt, temperature=0.2)

    def fix(self, ctx: str, filename: str, code: str, issues: str) -> str:
        prompt = f"""{self.SYSTEM}

{ctx}

═══ FIX TASK ═══
File: {filename}

CURRENT CODE:
{str(code)[:3000]}

ISSUES TO FIX (ALL must be resolved):
{issues[:800]}

Rewrite the ENTIRE file fixing all issues.
Keep all working logic. Fix only what's broken.
Output ONLY raw Python. No markdown fences."""
        return query_llm(prompt, temperature=0.15)


# ══════════════════════════════════════════════════════════════════════
# SUB-AGENT: Frontend Engineer
# ══════════════════════════════════════════════════════════════════════

class FrontendEngineer:
    """
    Specialises in HTML templates.
    Expertise: Jinja2, Bootstrap 5.3, semantic HTML, accessibility.
    Contract responsibility: Produce ALL element IDs listed in html_element_ids.
    Apply ALL CSS classes listed in css_classes.
    """

    SYSTEM = """You are a senior frontend engineer specialising in Jinja2 templates and Bootstrap 5.3.
You write semantic, accessible HTML. Every element ID in the technical contract MUST appear in your output.
Every CSS class in the contract MUST be applied to the correct elements. You never invent IDs or classes
that aren't in the contract — because JavaScript and CSS depend on exactly these names."""

    def build(self, ctx: str, filename: str, purpose: str, key_contents: str, state: PipelineState) -> str:
        # Extract contract IDs and classes for explicit injection
        contract = state.technical_contract if isinstance(state.technical_contract, dict) else {}
        html_ids = contract.get("html_element_ids", {})
        css_cls  = contract.get("css_classes", {})

        ids_required = "\n".join(
            f"  <{v.get('tag','div')} id=\"{k}\"> — {v.get('purpose','')}"
            for k, v in html_ids.items()
        ) if html_ids else "  (none specified — infer from routes and JS)"

        classes_required = "\n".join(
            f"  class=\"{k}\" — {v}"
            for k, v in css_cls.items()
        ) if css_cls else "  (none specified — use Bootstrap)"

        prompt = f"""{self.SYSTEM}

{ctx}

═══ YOUR TASK ═══
You are the Frontend Engineer. Build: {filename}
Purpose: {purpose}
Spec: {key_contents}

FRONTEND ENGINEER RULES — NON-NEGOTIABLE:
1. These element IDs are REQUIRED in your output (JavaScript depends on them):
{ids_required}

2. These CSS classes are REQUIRED on the appropriate elements:
{classes_required}

3. Every button that triggers an action MUST have data-value="<value>" attribute
4. Bootstrap 5.3 CDN: https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css
5. Bootstrap 5.3 JS: https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js
6. Include {{ url_for('static', filename='css/style.css') }} and {{ url_for('static', filename='js/script.js') }}
7. Forms that submit via JS (fetch/AJAX): no action or method needed — JS handles submission
8. NO inline JavaScript — all JS goes in the .js file
9. Use Jinja2 syntax: {{{{ variable }}}}, {{% if %}}, {{% for %}}
10. Reference route URLs with {{ url_for('route_name') }} for links and form actions

Output ONLY raw HTML. No markdown fences."""
        return query_llm(prompt, temperature=0.25)

    def fix(self, ctx: str, filename: str, code: str, issues: str) -> str:
        prompt = f"""{self.SYSTEM}

{ctx}

═══ FIX TASK ═══
File: {filename}

CURRENT HTML:
{str(code)[:3000]}

ISSUES TO FIX:
{issues[:800]}

Rewrite the ENTIRE HTML file fixing all issues.
Preserve all correct element IDs and class names.
Output ONLY raw HTML. No markdown fences."""
        return query_llm(prompt, temperature=0.2)


# ══════════════════════════════════════════════════════════════════════
# SUB-AGENT: UI Engineer
# ══════════════════════════════════════════════════════════════════════

class UIEngineer:
    """
    Specialises in CSS/styling.
    Expertise: Grid, Flexbox, dark themes, responsive design, animations.
    Contract responsibility: Style ALL classes listed in css_classes.
    Never invent class names — only style what's in the contract + Bootstrap.
    """

    SYSTEM = """You are a senior UI engineer and visual designer with deep CSS expertise.
You create polished, professional interfaces. Dark themes, clean typography, subtle animations.
Every CSS class in the technical contract MUST be defined in your stylesheet.
You never invent class names that don't exist in the contract — HTML will use these exact names."""

    def build(self, ctx: str, filename: str, purpose: str, key_contents: str, state: PipelineState) -> str:
        contract = state.technical_contract if isinstance(state.technical_contract, dict) else {}
        css_cls  = contract.get("css_classes", {})

        classes_to_style = "\n".join(
            f"  .{k}: {v}"
            for k, v in css_cls.items()
        ) if css_cls else "  (style for Bootstrap-based layout)"

        prompt = f"""{self.SYSTEM}

{ctx}

═══ YOUR TASK ═══
You are the UI Engineer. Build: {filename}
Purpose: {purpose}
Spec: {key_contents}

UI ENGINEER RULES:
1. Style EVERY class in this contract:
{classes_to_style}

2. Design philosophy:
   - Dark background (#0d1117 or similar) — modern SaaS feel
   - High contrast text for readability
   - Subtle hover/active states on interactive elements (transform: scale, brightness filter)
   - Smooth transitions (150-200ms) on hover/active
   - Responsive design (mobile-first, flexbox/grid)
   - No external fonts unless Google Fonts CDN is acceptable

3. For calculator-style apps: grid layouts with equal-sized buttons, prominent display area
4. For dashboard apps: clean sidebar/main layout, card-based content areas
5. Variables at :root for theming (colors, spacing)
6. :focus-visible outline for keyboard accessibility

Output ONLY raw CSS. No markdown fences."""
        return query_llm(prompt, temperature=0.3)

    def fix(self, ctx: str, filename: str, code: str, issues: str) -> str:
        prompt = f"""{self.SYSTEM}

Fix: {filename}
Issues: {issues[:600]}
Current CSS (first 2000 chars):
{str(code)[:2000]}
Output ONLY raw CSS. No fences."""
        return query_llm(prompt, temperature=0.2)


# ══════════════════════════════════════════════════════════════════════
# SUB-AGENT: Integration Engineer
# ══════════════════════════════════════════════════════════════════════

class IntegrationEngineer:
    """
    Specialises in JavaScript — the glue between frontend and backend.
    Expertise: fetch API, async/await, DOM manipulation, event delegation.
    Contract responsibility: Call ONLY routes listed in api_endpoints,
    query ONLY IDs listed in html_element_ids, expect EXACTLY the response shapes defined.
    """

    SYSTEM = """You are a senior JavaScript integration engineer. Your job is to wire the
frontend UI to the backend API. You use modern ES6+ (async/await, arrow functions, template literals).
You read the technical contract and call EXACTLY those API endpoints, using EXACTLY those element IDs.
You never invent element IDs — you only use what's in the contract and the HTML.
You never invent API routes — you only call what the backend exposes.
You write defensive code: null-checks, try/catch, user-friendly error messages."""

    def build(self, ctx: str, filename: str, purpose: str, key_contents: str, state: PipelineState) -> str:
        contract  = state.technical_contract if isinstance(state.technical_contract, dict) else {}
        html_ids  = contract.get("html_element_ids", {})
        endpoints = contract.get("api_endpoints", {})
        js_calls  = contract.get("js_api_calls", {})

        # Inject domain-specific frontend rules
        domain_rules = get_domain_rules(
            str(state.problem_title or ""),
            str(state.problem_description or "")
        )
        domain_injection = ""
        if domain_rules.get("frontend_rules"):
            domain_injection = f"\n⚠️ DOMAIN-SPECIFIC RULES (MANDATORY):\n{domain_rules['frontend_rules']}\n"

        ids_available = "\n".join(
            f"  #{k} ({v.get('tag','?')}): {v.get('purpose','')}"
            for k, v in html_ids.items()
        ) if html_ids else "  (infer from HTML file above)"

        routes_available = "\n".join(
            f"  {route}: request={info.get('request_fields',[])}, response={info.get('response_fields',[])}"
            for route, info in endpoints.items()
        ) if endpoints else "  (infer from Python file above)"

        response_shapes = "\n".join(
            f"  {route}: {json.dumps(info.get('response_shape',{}))}"
            for route, info in endpoints.items()
            if info.get("response_shape")
        ) if endpoints else "  (infer from Python file above)"

        js_fn_notes = "\n".join(
            f"  {fn}: {desc}"
            for fn, desc in js_calls.items()
        ) if js_calls else "  (implement based on endpoints above)"

        prompt = f"""{self.SYSTEM}

{ctx}

═══ YOUR TASK ═══
You are the Integration Engineer. Build: {filename}
Purpose: {purpose}
Spec: {key_contents}

{domain_injection}
INTEGRATION ENGINEER CONTRACT — HARD RULES:

ELEMENT IDs YOU MUST USE (DO NOT invent others):
{ids_available}

API ROUTES YOU MUST CALL (DO NOT invent others):
{routes_available}

RESPONSE SHAPES FROM API (access EXACTLY these fields):
{response_shapes}

FUNCTIONS TO IMPLEMENT:
{js_fn_notes}

TECHNICAL RULES:
1. Use getElementById() with the EXACT IDs from the contract
2. Use querySelectorAll('[data-value]') for button event delegation on calculator-style apps
3. Use fetch() with async/await — never XMLHttpRequest
4. For POST with JSON: set Content-Type: application/json, body: JSON.stringify({{...}})
5. Always handle both success and error states in every fetch call
6. Show human-readable errors in the UI (not console.log only)
7. DOMContentLoaded wrapper for all initialization code
8. Null-check every getElementById result before using it
9. For history rendering: use innerHTML or createElement — never document.write()
10. Keyboard event listeners: document.addEventListener('keydown', ...) on document, not input

BANNED PATTERNS (will break the app):
  ✗ document.getElementById('display')  ← wrong ID (not in contract)
  ✗ fetch('/api/calculate')  ← wrong route (not in contract)
  ✗ data.result.value  ← wrong field access
  ✓ document.getElementById('calculator-input')  ← correct ID from contract
  ✓ fetch('/calculate', {{...}})  ← correct route from contract
  ✓ data.result  ← correct field from response shape

Output ONLY raw JavaScript. No markdown fences."""
        return query_llm(prompt, temperature=0.2)

    def build_json(self, ctx: str, filename: str, purpose: str, key_contents: str) -> str:
        prompt = f"""Build a valid JSON file: {filename}
Purpose: {purpose}
Expected contents: {key_contents}
Context (for consistency):
{ctx[:500]}
Output ONLY valid JSON. No fences."""
        return query_llm(prompt, temperature=0.1)

    def fix(self, ctx: str, filename: str, code: str, issues: str) -> str:
        prompt = f"""{self.SYSTEM}

{ctx}

Fix: {filename}
Issues: {issues[:800]}

Current JS:
{str(code)[:3000]}

Fix all issues. Ensure all element IDs and API routes match the contract above.
Output ONLY raw JavaScript. No fences."""
        return query_llm(prompt, temperature=0.15)


# ══════════════════════════════════════════════════════════════════════
# SUB-AGENT: Extension Engineer
# ══════════════════════════════════════════════════════════════════════

class ExtensionEngineer:
    """
    Specialises in Chrome Extensions (Manifest V3).
    Expertise: service workers, content scripts, chrome.* APIs, messaging.
    """

    SYSTEM = """You are a senior Chrome Extension developer specialising in Manifest V3.
You know the chrome.* APIs deeply: chrome.tabs, chrome.storage, chrome.scripting, chrome.runtime.
Service workers have no DOM access — you use chrome.storage.local for all persistence.
Content scripts run in page context — you communicate via chrome.runtime.sendMessage.
You write complete, working extension code that installs and runs without errors."""

    def build(self, ctx: str, filename: str, purpose: str, key_contents: str, state: PipelineState) -> str:
        fn = filename.lower()
        if fn == "manifest.json" or ("manifest" in fn and fn.endswith(".json")):
            prompt = self._manifest_prompt(ctx, filename, purpose, key_contents, state)
        elif "background" in fn:
            prompt = self._background_prompt(ctx, filename, purpose, key_contents)
        elif "content" in fn:
            prompt = self._content_prompt(ctx, filename, purpose, key_contents)
        elif fn.endswith(".html"):
            prompt = self._popup_html_prompt(ctx, filename, purpose, key_contents)
        elif fn.endswith(".js"):
            prompt = self._popup_js_prompt(ctx, filename, purpose, key_contents)
        else:
            prompt = f"{self.SYSTEM}\nBuild: {filename}\nPurpose: {purpose}\nSpec: {key_contents}\n{ctx}\nOutput only raw content, no fences."

        return query_llm(prompt, temperature=0.2)

    def _manifest_prompt(self, ctx, filename, purpose, key_contents, state):
        # Infer what files exist to build correct manifest
        files_in_plan = [f.get("filename","") for f in state.file_plan]
        has_background = any("background" in f for f in files_in_plan)
        has_content    = any("content" in f and f.endswith(".js") for f in files_in_plan)
        has_popup      = any("popup.html" in f for f in files_in_plan)

        return f"""{self.SYSTEM}

{ctx}

Build: manifest.json
Purpose: {purpose}
Spec: {key_contents}

MANIFEST V3 RULES:
- manifest_version: 3 (REQUIRED)
- background: {{"service_worker": "background.js"}} {'(include this)' if has_background else '(omit if no background.js)'}
- content_scripts: [{{"matches": ["<all_urls>"], "js": ["content.js"]}}] {'(include this)' if has_content else '(omit if no content.js)'}
- action: {{"default_popup": "popup.html"}} {'(include this)' if has_popup else '(omit if no popup)'}
- permissions: include only what is actually USED
- host_permissions: ["<all_urls>"] only if content scripts or scripting API is used
- DO NOT include icons array (no icon files generated)
- version: "1.0.0", name from product vision

Output ONLY raw valid JSON. No fences. No JS-style comments."""

    def _background_prompt(self, ctx, filename, purpose, key_contents):
        return f"""{self.SYSTEM}

{ctx}

Build: {filename} (Service Worker)
Purpose: {purpose}
Spec: {key_contents}

SERVICE WORKER RULES:
- NO DOM access whatsoever (no document, no window, no localStorage)
- Use chrome.storage.local.get/set for ALL persistence (Promise-based)
- Use chrome.tabs.onActivated.addListener for tab switch events
- Use chrome.runtime.onMessage.addListener for messages from content/popup
- Use self.addEventListener('install', ...) for initialization if needed
- Always respond to messages: sendResponse({{...}}) and return true for async

Output ONLY raw JavaScript. No fences."""

    def _content_prompt(self, ctx, filename, purpose, key_contents):
        return f"""{self.SYSTEM}

{ctx}

Build: {filename} (Content Script)
Purpose: {purpose}
Spec: {key_contents}

CONTENT SCRIPT RULES:
- Has full DOM access to the current page
- Use chrome.runtime.sendMessage to communicate with background
- Use chrome.runtime.onMessage.addListener to receive messages
- Be defensive — the page DOM may change; always null-check before accessing elements
- Do NOT use chrome.tabs API (not available in content scripts)

Output ONLY raw JavaScript. No fences."""

    def _popup_html_prompt(self, ctx, filename, purpose, key_contents):
        return f"""{self.SYSTEM}

{ctx}

Build: {filename} (Extension Popup)
Purpose: {purpose}
Spec: {key_contents}

POPUP HTML RULES:
- Width: 320-400px (set via CSS, not HTML attributes)
- Include popup.js via <script src="popup.js"></script> at end of body
- Include inline CSS or <link rel="stylesheet" href="popup.css"> if CSS file exists
- Do NOT include Bootstrap CDN (popup is sandboxed — CDN calls may be blocked)
- Include element IDs that popup.js will reference

Output ONLY raw HTML. No fences."""

    def _popup_js_prompt(self, ctx, filename, purpose, key_contents):
        return f"""{self.SYSTEM}

{ctx}

Build: {filename} (Popup JavaScript)
Purpose: {purpose}
Spec: {key_contents}

POPUP JS RULES:
- DOMContentLoaded wrapper for all init code
- Use chrome.tabs.query to get current tab
- Use chrome.runtime.sendMessage to talk to background
- Use chrome.storage.local.get to read persisted data

Output ONLY raw JavaScript. No fences."""

    def fix(self, ctx: str, filename: str, code: str, issues: str) -> str:
        prompt = f"""{self.SYSTEM}
Fix: {filename}
Issues: {issues[:600]}
Current code:
{str(code)[:2500]}
Output ONLY raw code. No fences."""
        return query_llm(prompt, temperature=0.15)
