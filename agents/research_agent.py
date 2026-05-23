# GENESIS — Research Agent
# Deep-dives into the problem: gathers requirements, user personas, constraints.
# Uses web search + LLM synthesis to produce actionable specs.

from core.llm import query_llm_json, query_llm
from core.state import PipelineState

# Reuse search from gap agent
from agents.gap_agent import ddg_search


class ResearchAgent:
    """Deep research on the problem to produce clear requirements for the Architect."""

    def run(self, state: PipelineState):
        problem = state.problem_title
        description = state.problem_description
        pain = state.problem_user_pain
        domain = state.problem_domain
        gap = state.gap_summary
        existing = state.existing_solutions

        # ── Phase 1: Gather more context via search ────────────────
        research_queries = [
            f"{problem} user requirements features",
            f"{problem} how people currently solve this",
            f"{problem} pain points frustrations",
            f"build {problem} tutorial approach",
        ]

        search_context = []
        for q in research_queries:
            results = ddg_search(q, max_results=4)
            for r in results:
                if r.get("snippet"):
                    search_context.append(f"[{r['title']}] {r['snippet'][:200]}")

        research_material = "\n".join(search_context[:12])

        # ── Phase 2: LLM synthesizes research into specs ───────────
        existing_str = ""
        if existing:
            existing_str = "Existing solutions and their limitations:\n"
            for sol in existing[:5]:
                existing_str += f"- {sol.get('name', '?')}: {sol.get('limitation', 'unknown limitation')}\n"

        prompt = f"""You are a senior product researcher preparing specs for a software prototype.

PROBLEM: {problem}
DESCRIPTION: {description}
USER PAIN: {pain}
DOMAIN: {domain}
MARKET GAP ANALYSIS: {gap}
{existing_str}

ADDITIONAL RESEARCH:
{research_material if research_material else "(Limited web results available)"}

Based on all this, produce a detailed research brief. Respond with JSON:
{{
  "research_findings": "3-5 paragraph summary of the problem space, how people currently cope, and what an ideal solution looks like",
  "target_users": "Primary user persona: who they are, what they do, their technical skill level",
  "key_requirements": [
    "Requirement 1: specific, measurable feature",
    "Requirement 2: ...",
    "Requirement 3: ...",
    "Requirement 4: ...",
    "Requirement 5: ..."
  ],
  "constraints": [
    "Must be 100% free (no paid APIs or services)",
    "Must work offline OR be self-hostable",
    "Other relevant constraints..."
  ],
  "suggested_approach": "High-level technical approach in 2-3 sentences",
  "mvp_scope": "What the MINIMUM viable prototype must do (keep it focused and buildable)"
}}

IMPORTANT:
- Be specific and actionable, not vague
- The prototype will be built by an AI coder, so requirements must be crystal clear
- Focus on the MVP — what's the smallest thing that demonstrates value
- Remember: everything must be FREE, no paid APIs
"""
        research = query_llm_json(prompt)

        if research.get("parse_error"):
            # Fallback: generate minimal specs
            state.research_findings = f"Problem: {problem}. Users face: {pain}. Gap analysis indicates opportunity."
            state.target_users = "General users facing this problem"
            state.key_requirements = [
                f"Core functionality: solve {problem}",
                "Simple, intuitive interface",
                "No external paid dependencies",
                "Works locally or self-hosted",
            ]
            state.constraints = [
                "100% free — no paid APIs",
                "Python-based prototype",
                "Runnable on a standard laptop",
            ]
            return

        # Ensure all values are the right type — LLMs can return anything
        findings = research.get("research_findings", "")
        state.research_findings = str(findings) if not isinstance(findings, str) else findings

        users = research.get("target_users", "")
        state.target_users = str(users) if not isinstance(users, str) else users

        reqs = research.get("key_requirements", [])
        state.key_requirements = [str(r) for r in reqs] if isinstance(reqs, list) else [str(reqs)]

        cons = research.get("constraints", ["Must be 100% free", "Python-based"])
        state.constraints = [str(c) for c in cons] if isinstance(cons, list) else [str(cons)]
