# GENESIS — Product Manager Agent
# Translates raw problem + research into structured user stories, acceptance criteria,
# and a prioritised feature backlog. Everything the team builds must trace back to here.

from core.llm import query_llm_json, query_llm
from core.state import PipelineState


class ProductManagerAgent:
    """
    Acts as a senior Product Manager.
    - Owns the WHAT and the WHY
    - Produces user stories with acceptance criteria
    - Defines the MVP boundary so the team doesn't over-engineer
    - Sets the product vision that every other agent aligns to
    """

    def run(self, state: PipelineState):
        problem   = str(state.problem_title or "")
        pain      = str(state.problem_user_pain or "")
        users     = str(state.target_users or "General users")
        gap       = str(state.gap_summary or "")
        research  = str(state.research_findings or "")
        existing  = state.existing_solutions if isinstance(state.existing_solutions, list) else []
        reqs      = state.key_requirements if isinstance(state.key_requirements, list) else []

        existing_str = "\n".join(
            f"  - {s.get('name','?')}: {s.get('limitation','?')}"
            for s in existing[:5]
        ) if existing else "  (none found)"

        reqs_str = "\n".join(f"  {i+1}. {r}" for i, r in enumerate(reqs)) if reqs else "  (none yet)"

        prompt = f"""You are a senior Product Manager with 12+ years of experience shipping products
that real users love. You are NOT a developer — you think in outcomes, not implementation.

═══ CONTEXT ═══
PROBLEM: {problem}
USER PAIN: {pain}
TARGET USERS: {users}
MARKET GAP: {gap}

EXISTING COMPETITORS AND THEIR GAPS:
{existing_str}

RESEARCH FINDINGS:
{research[:600]}

RAW REQUIREMENTS IDENTIFIED:
{reqs_str}

═══ YOUR TASK ═══
Define the product with enough precision that an engineering team can build it end-to-end
without asking you a single clarifying question.

Produce a JSON response with this exact structure:

{{
  "product_vision": "One sentence: what this product IS and WHO it is FOR and WHAT outcome it delivers. E.g.: 'An offline Flask web app that gives students and professionals a full scientific calculator with persistent history — no internet required.'",

  "user_stories": [
    {{
      "id": "US-1",
      "role": "student",
      "want": "enter mathematical expressions using a keyboard and button interface",
      "so_that": "I can perform calculations quickly without memorising Python syntax",
      "priority": "MUST",
      "acceptance_criteria": [
        "Calculator displays a text input field pre-filled with the expression",
        "Clicking any button appends its value to the expression field",
        "Pressing Enter or clicking '=' submits the expression",
        "Result appears below the input within 500ms",
        "Incorrect expressions show a human-readable error message, not a stack trace"
      ]
    }}
  ],

  "feature_priority": [
    {{"feature": "Basic arithmetic (+, -, *, /)", "priority": "MUST", "rationale": "Core calculator function"}},
    {{"feature": "Scientific functions (sin, cos, tan, log, ln, sqrt)", "priority": "MUST", "rationale": "Differentiator from basic calculator"}},
    {{"feature": "Persistent calculation history", "priority": "MUST", "rationale": "Key user story requirement"}},
    {{"feature": "Recall history into input", "priority": "SHOULD", "rationale": "Productivity improvement"}},
    {{"feature": "Keyboard shortcuts", "priority": "SHOULD", "rationale": "Power user UX"}},
    {{"feature": "Clear all history", "priority": "COULD", "rationale": "Nice to have housekeeping"}}
  ],

  "mvp_definition": "Exactly what the minimum viable prototype must contain to be considered done. One paragraph.",

  "out_of_scope": ["Feature X — deferred to v2", "Feature Y — out of scope"],

  "done_criteria": [
    "Application starts with python main.py and is accessible at http://localhost:5000",
    "User can type an expression and receive a correct result",
    "Results are saved to SQLite and visible in the history panel",
    "All 8+ scientific functions return correct results",
    "App works with no internet connection"
  ]
}}

RULES:
- Every acceptance criterion must be TESTABLE — a QA engineer can verify it without asking questions
- MUST items are non-negotiable for the prototype. SHOULD items are included if time allows. COULD items are stretch goals.
- Keep it to 5-8 user stories maximum — quality over quantity
- The done_criteria are your Definition of Done — the PM signs off only when ALL are met
- Prioritise UX correctness (IDs match, buttons work, forms submit) over feature count
"""
        result = query_llm_json(prompt)

        if result.get("parse_error"):
            # Fallback to sensible defaults
            state.product_vision = f"A working prototype that solves: {problem}"
            state.user_stories = [
                {
                    "id": "US-1", "role": "user",
                    "want": f"use the {problem} application",
                    "so_that": "my problem is solved",
                    "priority": "MUST",
                    "acceptance_criteria": [
                        "Application starts without errors",
                        "Core functionality works end-to-end",
                        "UI is navigable and all buttons/links work",
                    ]
                }
            ]
            state.feature_priority = [{"feature": f"Core {problem} functionality", "priority": "MUST", "rationale": "MVP"}]
            state.acceptance_criteria = ["Application starts", "Core feature works", "No crash on normal usage"]
            state.delivery_checklist = ["App starts with python main.py", "Core feature demonstrated"]
            return

        state.product_vision       = str(result.get("product_vision", ""))
        state.user_stories         = result.get("user_stories", [])
        state.feature_priority     = result.get("feature_priority", [])
        state.delivery_checklist   = result.get("done_criteria", [])

        # Flatten acceptance criteria from all user stories for easy reference
        flat_criteria = []
        for us in state.user_stories:
            flat_criteria.extend(us.get("acceptance_criteria", []))
        state.acceptance_criteria = flat_criteria

        # Append out-of-scope note to constraints
        out_of_scope = result.get("out_of_scope", [])
        if out_of_scope:
            state.constraints = list(state.constraints) + [f"OUT OF SCOPE: {x}" for x in out_of_scope]

        # Inject MVP definition into research findings for downstream agents
        mvp = result.get("mvp_definition", "")
        if mvp:
            state.research_findings = str(state.research_findings or "") + f"\n\nMVP DEFINITION (from Product Manager):\n{mvp}"
