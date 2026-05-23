# GENESIS — Architect Agent v5
# Produces TWO outputs:
#   1. Architecture design (project name, stack, file plan)
#   2. Technical Contract (API routes, HTML element IDs, CSS classes, DB schema, Jinja vars)
#
# The Technical Contract is the single source of truth shared by ALL builder sub-agents
# and validated by ALL tester sub-agents. This is what prevents ID mismatches.

import re
import json
from core.llm import query_llm_json, query_llm
from core.state import PipelineState


# ══════════════════════════════════════════════════════════════════════
# DOMAIN KNOWLEDGE BASE — injected into architect + builder prompts
# ══════════════════════════════════════════════════════════════════════

DOMAIN_RULES = {
    "calculator": {
        "keywords": ["calculator", "arithmetic", "scientific calculator", "math", "computation"],
        "backend_rules": """
CALCULATOR-SPECIFIC BACKEND RULES — READ EVERY WORD, THESE ARE MANDATORY:

══ PREPROCESSING FUNCTION — MUST BE EXACTLY LIKE THIS ══
import re, math

def preprocess(expression, angle_mode='deg'):
    expr = expression.strip()
    expr = expr.replace('^', '**')           # power operator
    expr = re.sub(r'\bpi\b', 'math.pi', expr)   # WORD BOUNDARY — 'pi' only, not 'apin'
    expr = re.sub(r'\be\b', 'math.e', expr)     # WORD BOUNDARY — 'e' only, not inside 'exp','sqrt','expression'
    expr = re.sub(r'\bsqrt[(]', 'math.sqrt(', expr)
    expr = re.sub(r'\babs[(]', 'abs(', expr)
    expr = re.sub(r'\blog[(]', 'math.log10(', expr)    # log base 10
    expr = re.sub(r'\bln[(]', 'math.log(', expr)       # natural log
    expr = re.sub(r'\bexp[(]', 'math.exp(', expr)
    if angle_mode == 'deg':
        # Wrap trig args in radians conversion: sin(x) → math.sin(math.radians(x))
        # Use regex to wrap the ENTIRE argument: sin( → math.sin(math.radians(
        # BUT we must also close the extra paren — use a helper:
        for fn in ['sin', 'cos', 'tan']:
            expr = re.sub(rf'\b{fn}[(]', f'math.{fn}(math.radians(', expr)
            # After this, every sin(X) becomes math.sin(math.radians(X
            # We need to close the extra paren — find each occurrence and add ')'
        # Simpler approach that actually works: replace in safe_eval globals
        # Use a wrapper function instead:
        pass  # see safe_eval implementation below
    else:
        for fn in ['sin', 'cos', 'tan']:
            expr = re.sub(rf'\b{fn}[(]', f'math.{fn}(', expr)
        for fn in ['asin', 'acos', 'atan']:
            expr = re.sub(rf'\b{fn}[(]', f'math.{fn}(', expr)
    return expr

DO NOT USE str.replace() for 'e' or 'pi' — it breaks words like 'exp', 'sqrt', 'expression'.
ALWAYS use re.sub(r'\bword\b', ...) for constant replacement.

══ CORRECT TRIG IMPLEMENTATION — USE THIS PATTERN ══
Instead of the broken paren-nesting approach, pass degree-aware wrappers via eval globals:

def make_math_env(angle_mode='deg'):
    import math
    if angle_mode == 'deg':
        env = {
            '__builtins__': {},
            'math': math,
            'sin': lambda x: math.sin(math.radians(x)),
            'cos': lambda x: math.cos(math.radians(x)),
            'tan': lambda x: math.tan(math.radians(x)),
            'asin': lambda x: math.degrees(math.asin(x)),
            'acos': lambda x: math.degrees(math.acos(x)),
            'atan': lambda x: math.degrees(math.atan(x)),
            'sqrt': math.sqrt, 'log': math.log10, 'ln': math.log,
            'log2': math.log2, 'exp': math.exp, 'abs': abs,
            'pi': math.pi, 'e': math.e,
        }
    else:
        env = {
            '__builtins__': {},
            'math': math,
            'sin': math.sin, 'cos': math.cos, 'tan': math.tan,
            'asin': math.asin, 'acos': math.acos, 'atan': math.atan,
            'sqrt': math.sqrt, 'log': math.log10, 'ln': math.log,
            'log2': math.log2, 'exp': math.exp, 'abs': abs,
            'pi': math.pi, 'e': math.e,
        }
    return env

def safe_eval(expression, angle_mode='deg'):
    try:
        expr = expression.replace('^', '**')  # only safe substitution
        env = make_math_env(angle_mode)
        result = eval(expr, env)
        if isinstance(result, float):
            if result == int(result) and abs(result) < 1e15:
                return str(int(result))
            return f'{result:.10g}'
        return str(result)
    except ZeroDivisionError: return 'Error: Division by zero'
    except OverflowError:     return 'Error: Number too large'
    except ValueError as ex:  return f'Error: {ex}'
    except Exception as ex:   return f'Error: {ex}'

══ ROUTES ══
1. GET /  MUST return render_template('index.html') — NEVER return a plain string!
2. POST /calculate: accepts JSON {expression, angle_mode?}, returns {result, history}
3. GET /history: returns {history: [...]}
4. POST /clear_history: returns {history: []}
5. app.run(host='0.0.0.0', port=5000, debug=True)
6. init_db() called inside: with app.app_context(): init_db()
   OR inside if __name__ == '__main__': before app.run()
""",
        "frontend_rules": """
CALCULATOR-SPECIFIC FRONTEND RULES — MANDATORY BUTTON LAYOUT:

ROW 1 — Scientific (span full width): sin( | cos( | tan( | log( | ln( | sqrt( | exp( | ^ | pi | e
ROW 2 — Control:  AC  | DEL |  (  |  )
ROW 3 — Numbers:   7  |  8  |  9  |  ÷
ROW 4:              4  |  5  |  6  |  ×
ROW 5:              1  |  2  |  3  |  −
ROW 6:              0  |  .  |  =  |  +

BUTTON DATA-VALUE RULES (critical — JS reads these):
- 'sin(' button → data-value="sin("   (includes the opening paren!)
- 'cos(' button → data-value="cos("
- 'tan(' button → data-value="tan("
- 'log(' button → data-value="log("
- 'ln('  button → data-value="ln("
- 'sqrt(' button → data-value="sqrt("
- 'exp(' button → data-value="exp("
- 'pi' button → data-value="pi"
- 'e' button  → data-value="e"
- '^'  button → data-value="^"
- 'AC' button → data-value="AC"  (clears input AND result)
- 'DEL'/'⌫' button → data-value="DEL"  (removes last char)

JAVASCRIPT SWITCH CASES — MUST HANDLE:
  case 'AC': calculatorInput.value=''; calculatorResult.textContent='0'; break;
  case 'DEL': calculatorInput.value = calculatorInput.value.slice(0,-1); break;
  case '=': submitExpression(); break;
  default: calculatorInput.value += value; break;  // appends ANYTHING else directly

This means sin(, cos(, etc. are appended with the paren already included.
The backend receives: sin(90) and evaluates it correctly via the math env.

ANGLE MODE TOGGLE BUTTON (DEG/RAD):
  <button id="angle-mode-btn" data-value="toggle-angle">DEG</button>
  When clicked: toggle angleMode variable ('deg' ↔ 'rad'), update button text, show indicator.

CALCULATOR DISPLAY:
  - Top section: expression input (id="calculator-input", large, editable text field)
  - Below input: result display (id="calculator-result", large, read-only, shows '0' initially)
  - History panel: id="history-list" showing past calculations with recall-on-click
""",
        "functional_tests": [
            # Core arithmetic
            {"description": "Basic addition", "method": "POST", "route": "/calculate",
             "body": {"expression": "2+2"}, "expect_field": "result", "expect_contains": "4"},
            {"description": "Multiplication", "method": "POST", "route": "/calculate",
             "body": {"expression": "3*7"}, "expect_field": "result", "expect_contains": "21"},
            {"description": "Division", "method": "POST", "route": "/calculate",
             "body": {"expression": "10/4"}, "expect_field": "result", "expect_contains": "2.5"},
            # Power
            {"description": "Power operator", "method": "POST", "route": "/calculate",
             "body": {"expression": "2^10"}, "expect_field": "result", "expect_contains": "1024"},
            # Scientific functions
            {"description": "Square root", "method": "POST", "route": "/calculate",
             "body": {"expression": "sqrt(16)"}, "expect_field": "result", "expect_contains": "4"},
            {"description": "sin 90 degrees", "method": "POST", "route": "/calculate",
             "body": {"expression": "sin(90)", "angle_mode": "deg"},
             "expect_field": "result", "expect_contains": "1"},
            {"description": "cos 0 degrees", "method": "POST", "route": "/calculate",
             "body": {"expression": "cos(0)", "angle_mode": "deg"},
             "expect_field": "result", "expect_contains": "1"},
            # Constants — these catch the str.replace('e') bug
            {"description": "Pi constant", "method": "POST", "route": "/calculate",
             "body": {"expression": "pi"}, "expect_field": "result", "expect_contains": "3.14"},
            {"description": "e constant", "method": "POST", "route": "/calculate",
             "body": {"expression": "e"}, "expect_field": "result", "expect_contains": "2.71"},
            # UI endpoint — catches the 'return string' bug in GET /
            {"description": "Home page returns HTML", "method": "GET", "route": "/",
             "body": {}, "expect_field": None, "expect_type": "html",
             "expect_status": 200, "expect_content_type": "text/html"},
            {"description": "History endpoint", "method": "GET", "route": "/history",
             "body": {}, "expect_field": "history", "expect_type": "list"},
        ],
    },
    "todo": {
        "keywords": ["todo", "task manager", "task list", "to-do", "checklist"],
        "backend_rules": """
TODO APP BACKEND RULES:
1. Tasks table: id, title, description, completed (BOOLEAN DEFAULT 0), created_at, priority
2. PATCH /tasks/<id> for toggling completion — do NOT delete and recreate
3. Validate title is not empty before INSERT
4. Return full task object after create/update, not just status
""",
        "frontend_rules": """
TODO APP FRONTEND RULES:
1. Checkbox click must send PATCH to toggle completion — not form submit
2. New task form must clear after successful submission
3. Completed tasks should have visual strikethrough
4. Filter buttons (All/Active/Done) must work client-side without page reload
""",
        "functional_tests": [
            {"description": "Create task", "method": "POST", "route": "/tasks",
             "body": {"title": "Test task"}, "expect_field": "id", "expect_type": "int"},
            {"description": "List tasks", "method": "GET", "route": "/tasks",
             "body": {}, "expect_field": "tasks", "expect_type": "list"},
        ],
    },
}


def get_domain_rules(problem_title: str, problem_description: str = "") -> dict:
    """Return domain-specific rules based on problem keywords."""
    text = (problem_title + " " + problem_description).lower()
    for domain, rules in DOMAIN_RULES.items():
        if any(kw in text for kw in rules["keywords"]):
            return rules
    return {}


class ArchitectAgent:
    """
    Senior Software Architect.
    Designs end-to-end architecture AND produces the Technical Contract
    that every downstream agent must conform to.
    """

    def run(self, state: PipelineState):
        problem      = str(state.problem_title or "Unknown")
        description  = str(state.problem_description or "")
        requirements = state.key_requirements if isinstance(state.key_requirements, list) else []
        constraints  = state.constraints if isinstance(state.constraints, list) else []
        research     = str(state.research_findings or "")
        target       = str(state.target_users or "General users")
        gap_info     = str(state.gap_summary or "")
        vision       = str(state.product_vision or "")
        stories      = state.user_stories if isinstance(state.user_stories, list) else []
        priorities   = state.feature_priority if isinstance(state.feature_priority, list) else []
        criteria     = state.acceptance_criteria if isinstance(state.acceptance_criteria, list) else []

        feedback = ""
        if state.validation_notes and ("exhausted" in str(state.validation_notes) or "FAIL" in str(state.validation_notes)):
            feedback = f"""
⚠️  PRIOR BUILD FAILED — redesign to fix:
{str(state.validation_notes)[:600]}
Design a SIMPLER, more robust architecture.
"""

        setup_ctx = ""
        if hasattr(state, 'setup_answers') and state.setup_answers:
            lines = [f"  {k}: {'[PROVIDED]' if v else '[NOT PROVIDED — use demo/mock mode]'}"
                     for k, v in state.setup_answers.items()]
            setup_ctx = "USER-PROVIDED SETUP INFO:\n" + "\n".join(lines) + "\n"

        reqs_str = "\n".join(f"  - {r}" for r in requirements) or "  (none)"
        cons_str = "\n".join(f"  - {c}" for c in constraints) or "  (none)"

        must_features = [p.get("feature") for p in priorities if p.get("priority") == "MUST"]
        must_str = "\n".join(f"  - {f}" for f in must_features) if must_features else "  (see requirements)"

        stories_str = "\n".join(
            f"  {s.get('id','')}: {s.get('role','')} wants to {s.get('want','')}"
            for s in stories[:6]
        ) if stories else "  (none)"

        criteria_str = "\n".join(f"  - {c}" for c in criteria[:8]) if criteria else "  (none)"

        # Inject domain-specific knowledge
        domain_rules = get_domain_rules(problem, description)
        domain_ctx = ""
        if domain_rules:
            domain_ctx = f"\n═══ DOMAIN KNOWLEDGE (⚠️ HIGH PRIORITY — these rules are MANDATORY) ═══\n"
            if domain_rules.get("backend_rules"):
                domain_ctx += domain_rules["backend_rules"]
            if domain_rules.get("frontend_rules"):
                domain_ctx += domain_rules["frontend_rules"]

        prompt = f"""You are a principal software architect with 15+ years of experience.
You design systems that ACTUALLY WORK end-to-end, the first time.

═══ PRODUCT CONTEXT ═══
VISION: {vision}
PROBLEM: {problem}
DESCRIPTION: {description}
TARGET USERS: {target}
GAP: {gap_info}
{setup_ctx}{feedback}{domain_ctx}

MUST-HAVE FEATURES:
{must_str}

USER STORIES:
{stories_str}

ACCEPTANCE CRITERIA (the product MUST pass these):
{criteria_str}

REQUIREMENTS:
{reqs_str}

CONSTRAINTS:
{cons_str}

RESEARCH:
{research[:700]}

═══ CRITICAL ARCHITECTURE PRINCIPLE ═══
Every piece of code must reference the SAME identifiers.
If Python returns {{"result": "...", "history": [...]}}, JavaScript must read data.result and data.history.
If HTML has <div id="calculator-result">, JavaScript must use getElementById("calculator-result").
If a form has <input name="expression">, Flask must use request.json.get("expression") or request.form.get("expression").
The TECHNICAL CONTRACT below defines ALL shared identifiers upfront. Every agent must obey it.

═══ SOLUTION TYPE DECISION TREE ═══
- Problem involves BROWSER TABS / KEYBOARD / PAGE DOM → Chrome Extension (Manifest V3 + vanilla JS)
- Problem involves OS automation / file watching / hotkeys → Python CLI + scheduler
- Problem involves data/CRUD/dashboards/forms/reports → Flask web app
- Problem involves pure calculation/transformation, no UI → Flask + clean API + minimal UI

APPROVED STACKS:
  Web App / Dashboard: Python 3 + Flask 3.x + Jinja2 + Bootstrap 5.3 CDN + SQLite
  CLI Tool: Python 3 + argparse + rich
  Chrome Extension: Manifest V3 + vanilla JS (no Python unless there's a companion API)

BANNED:
  Streamlit, Django, FastAPI, React, Vue, Angular, any paid API, flask-restful

═══ RULES FOR FILE PLAN ═══
1. CORRECT ORDER in file_plan determines build order: Python → HTML → CSS → JS
2. 3–8 files max. No bloat.
3. Web apps: main.py + templates/ + static/ + requirements.txt + SETUP.md
4. Chrome extensions: manifest.json + background.js + content.js + popup.html/js
5. key_contents must list SPECIFIC things: exact route URLs, form field names, element IDs, function names
6. Always include SETUP.md

Respond ONLY with this JSON structure (no markdown fences, no comments):

{{
  "project_name": "snake-case-name",
  "solution_concept": "2-3 sentences explaining what the app does and how it solves the problem",
  "prototype_type": "web_app",
  "tech_stack": "Python 3, Flask 3.x, SQLite, Bootstrap 5.3, Vanilla JS",
  "architecture_plan": "How the components interact. Data flow description.",
  "setup_instructions": "Step-by-step post-generation instructions for the user",

  "technical_contract": {{
    "api_endpoints": {{
      "GET /": {{
        "description": "Serve the calculator HTML UI — MUST return render_template('index.html')",
        "request_fields": [],
        "response_fields": [],
        "response_shape": {{"content_type": "text/html"}}
      }},
      "POST /calculate": {{
        "description": "Evaluate a mathematical expression",
        "request_content_type": "application/json",
        "request_fields": ["expression"],
        "response_fields": ["result", "history"],
        "response_shape": {{"result": "string", "history": "array of {{id,expression,result,timestamp}}"}}
      }},
      "GET /history": {{
        "description": "Fetch calculation history",
        "request_fields": [],
        "response_fields": ["history"],
        "response_shape": {{"history": "array of {{id,expression,result,timestamp}}"}}
      }}
    }},
    "html_element_ids": {{
      "calculator-input": {{"tag": "input", "purpose": "text field where user types expression", "used_by_js": true}},
      "calculator-result": {{"tag": "div", "purpose": "displays current result", "used_by_js": true}},
      "history-list": {{"tag": "ul", "purpose": "renders history items", "used_by_js": true}},
      "clear-history-btn": {{"tag": "button", "purpose": "triggers history clear", "used_by_js": true}}
    }},
    "css_classes": {{
      "calculator-grid": "CSS grid container for keypad buttons, 4 columns",
      "btn-calc": "base class applied to ALL calculator buttons",
      "btn-num": "number buttons — neutral colour",
      "btn-op": "operator buttons — accent colour",
      "btn-sci": "scientific function buttons — teal colour",
      "btn-equals": "equals button — primary CTA colour",
      "btn-clear": "clear button — danger colour"
    }},
    "db_tables": {{
      "calculations": ["id INTEGER PRIMARY KEY AUTOINCREMENT", "expression TEXT NOT NULL", "result TEXT NOT NULL", "timestamp DATETIME DEFAULT CURRENT_TIMESTAMP"]
    }},
    "jinja_variables": {{
    }},
    "js_api_calls": {{
      "calculate()": "POST /calculate with JSON {{expression: string}} → {{result, history}}",
      "loadHistory()": "GET /history → {{history: array}}",
      "clearHistory()": "POST /clear_history → {{history: []}}"
    }}
  }},

  "file_plan": [
    {{
      "filename": "main.py",
      "purpose": "Flask app — all routes and SQLite logic",
      "key_contents": "Routes: GET /, POST /calculate (returns {{result, history}}), GET /history (returns {{history}}), POST /clear_history. DB table: calculations(id,expression,result,timestamp). Safe eval with math module."
    }},
    {{
      "filename": "templates/index.html",
      "purpose": "Calculator UI",
      "key_contents": "Bootstrap 5.3 CDN. Element IDs: calculator-input (input), calculator-result (div), history-list (ul), clear-history-btn (button). CSS classes: calculator-grid, btn-calc on every button. data-value attribute on every button."
    }},
    {{
      "filename": "static/css/style.css",
      "purpose": "Dark-theme professional styling",
      "key_contents": "Styles for: .calculator-grid (4-col grid), .btn-calc (base button), .btn-num, .btn-op, .btn-sci, .btn-equals, .btn-clear. Dark background, high contrast. Responsive."
    }},
    {{
      "filename": "static/js/script.js",
      "purpose": "Button events and API calls",
      "key_contents": "getElementById('calculator-input'), getElementById('calculator-result'), getElementById('history-list'). querySelectorAll('[data-value]') for buttons. fetch POST /calculate, fetch GET /history, fetch POST /clear_history."
    }},
    {{
      "filename": "requirements.txt",
      "purpose": "Python dependencies",
      "key_contents": "Flask>=3.0"
    }},
    {{
      "filename": "SETUP.md",
      "purpose": "Setup and run instructions",
      "key_contents": "pip install -r requirements.txt, python main.py, open http://localhost:5000"
    }}
  ]
}}
"""
        result = query_llm_json(prompt)

        if result.get("parse_error"):
            self._apply_fallback(state, problem)
            return

        state.project_name      = str(result.get("project_name", "genesis_prototype"))
        state.solution_concept  = str(result.get("solution_concept", ""))
        state.tech_stack        = str(result.get("tech_stack", "Python, Flask"))
        state.architecture_plan = str(result.get("architecture_plan", ""))
        state.prototype_type    = str(result.get("prototype_type", "web_app"))
        state.file_plan         = result.get("file_plan", [])

        # Store setup instructions
        if result.get("setup_instructions"):
            state.user_setup_instructions = (state.user_setup_instructions or "") + "\n" + str(result["setup_instructions"])

        # Store the Technical Contract — THE most important output
        contract = result.get("technical_contract", {})
        if isinstance(contract, dict) and contract:
            state.technical_contract = contract
        else:
            # Build a minimal contract from what we can infer
            state.technical_contract = self._infer_contract(state)

        # Inject domain-specific functional tests into contract
        if domain_rules.get("functional_tests"):
            state.technical_contract["functional_tests"] = domain_rules["functional_tests"]
        elif not state.technical_contract.get("functional_tests"):
            # Generate minimal smoke tests from endpoints
            state.technical_contract["functional_tests"] = self._infer_functional_tests(state)

        # Enforce correct build order in file_plan
        state.file_plan = self._enforce_build_order(state.file_plan)

        # Ensure essential files exist
        self._ensure_essential_files(state)

        # Always include SETUP.md
        filenames = [f.get("filename", "") for f in state.file_plan]
        if "SETUP.md" not in filenames:
            state.file_plan.append({
                "filename": "SETUP.md",
                "purpose": "Setup and run instructions",
                "key_contents": str(result.get("setup_instructions", "pip install + python main.py")),
            })

    def _enforce_build_order(self, file_plan: list) -> list:
        """Sort file plan so Python → HTML → CSS → JS → JSON → MD."""
        TYPE_ORDER = {
            ".py": 1, ".html": 2, ".htm": 2,
            ".css": 3, ".js": 4, ".json": 5,
            ".md": 9, ".txt": 9,
        }
        # requirements.txt always last among Python-adjacent
        def sort_key(f):
            fn = f.get("filename", "")
            if fn == "requirements.txt":
                return (8, fn)
            if fn == "SETUP.md":
                return (10, fn)
            ext = "." + fn.rsplit(".", 1)[-1].lower() if "." in fn else ""
            return (TYPE_ORDER.get(ext, 6), fn)

        return sorted(file_plan, key=sort_key)

    def _ensure_essential_files(self, state: PipelineState):
        """Ensure required files are always in the plan."""
        filenames = [f.get("filename", "") for f in state.file_plan]
        ptype     = state.prototype_type

        if ptype == "chrome_extension":
            if "manifest.json" not in filenames:
                state.file_plan.insert(0, {
                    "filename": "manifest.json",
                    "purpose": "Chrome Extension Manifest V3",
                    "key_contents": "manifest_version:3, service_worker background.js, action popup popup.html",
                })
            has_python = any(f.get("filename", "").endswith(".py") for f in state.file_plan)
            if not has_python:
                state.file_plan = [
                    f for f in state.file_plan
                    if f.get("filename") not in ("requirements.txt", "main.py")
                ]
        else:
            if "requirements.txt" not in filenames:
                state.file_plan.append({
                    "filename": "requirements.txt",
                    "purpose": "Python dependencies",
                    "key_contents": "Flask>=3.0",
                })
            if "main.py" not in filenames:
                state.file_plan.insert(0, {
                    "filename": "main.py",
                    "purpose": "Application entry point",
                    "key_contents": "Flask routes, DB init, business logic",
                })

    def _infer_contract(self, state: PipelineState) -> dict:
        """Build a minimal contract from file_plan key_contents when LLM didn't produce one."""
        contract = {
            "api_endpoints": {},
            "html_element_ids": {},
            "css_classes": {},
            "db_tables": {},
            "jinja_variables": {},
            "js_api_calls": {},
        }

        for f in state.file_plan:
            fn = f.get("filename", "")
            kc = f.get("key_contents", "")

            if fn.endswith(".py"):
                # Extract route patterns like POST /calculate, GET /history
                for m in re.finditer(r'(GET|POST|PUT|DELETE)\s+(/\S+)', kc):
                    method, route = m.group(1), m.group(2).rstrip(",.")
                    key = f"{method} {route}"
                    contract["api_endpoints"][key] = {
                        "description": f"{method} {route}",
                        "request_fields": [],
                        "response_fields": [],
                    }

            elif fn.endswith((".html", ".htm")):
                # Extract id="..." patterns
                for m in re.finditer(r'\bid=["\']([^"\']+)["\']', kc):
                    eid = m.group(1)
                    contract["html_element_ids"][eid] = {"tag": "element", "purpose": eid, "used_by_js": True}

        return contract

    def _infer_functional_tests(self, state: PipelineState) -> list:
        """Generate minimal smoke tests from the contract's API endpoints."""
        tests = []
        endpoints = state.technical_contract.get("api_endpoints", {})
        for endpoint, info in list(endpoints.items())[:3]:
            method, route = endpoint.split(" ", 1) if " " in endpoint else ("GET", endpoint)
            resp_fields = info.get("response_fields", [])
            tests.append({
                "description": f"Smoke: {endpoint}",
                "method": method,
                "route": route,
                "body": {},
                "expect_field": resp_fields[0] if resp_fields else None,
                "expect_type": "any",
            })
        return tests

    def _apply_fallback(self, state: PipelineState, problem: str):
        """Last-resort fallback when LLM parse fails completely."""
        slug = re.sub(r"[^a-z0-9]+", "_", problem.lower())[:30].strip("_")
        state.project_name      = slug or "genesis_prototype"
        state.solution_concept  = f"A Flask web app to solve: {problem}"
        state.tech_stack        = "Python 3, Flask 3.x, SQLite, Bootstrap 5.3"
        state.architecture_plan = "Simple Flask web application with SQLite backend"
        state.prototype_type    = "web_app"
        state.technical_contract = {
            "api_endpoints": {},
            "html_element_ids": {},
            "css_classes": {},
            "db_tables": {},
            "jinja_variables": {},
            "js_api_calls": {},
        }
        state.file_plan = [
            {"filename": "main.py",              "purpose": "Flask app",       "key_contents": "GET /, POST /action"},
            {"filename": "templates/index.html", "purpose": "Main UI",         "key_contents": "Bootstrap 5.3 form"},
            {"filename": "requirements.txt",     "purpose": "Dependencies",     "key_contents": "Flask>=3.0"},
            {"filename": "SETUP.md",             "purpose": "Setup guide",      "key_contents": "pip install + run"},
        ]
