# GENESIS — Gap Analysis Agent
# Checks online if adequate solutions already exist for the discovered problem.
# Searches ProductHunt, GitHub, Google, AlternativeTo to find existing tools.
# Scores the market gap and decides if it's worth building.

import requests
from core.llm import query_llm_json, query_llm
from core.state import PipelineState

HEADERS = {"User-Agent": "GENESIS-Gap/2.0"}
TIMEOUT = 12

# ── DuckDuckGo Search (free, no API key) ──────────────────────────
def ddg_search(query: str, max_results: int = 8) -> list:
    """Search via DuckDuckGo — completely free, no key required."""
    # Try new ddgs package first, fall back to duckduckgo_search, then REST fallback
    for pkg, cls in [("ddgs", "DDGS"), ("duckduckgo_search", "DDGS")]:
        try:
            import importlib
            mod = importlib.import_module(pkg)
            DDGS_cls = getattr(mod, cls)
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                with DDGS_cls() as ddgs_inst:
                    results = list(ddgs_inst.text(query, max_results=max_results))
            return [
                {"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")}
                for r in results
            ]
        except Exception:
            continue
    return _ddg_fallback(query, max_results)


def _ddg_fallback(query: str, max_results: int) -> list:
    """Fallback DuckDuckGo search using their instant answer API."""
    try:
        resp = requests.get(
            "https://api.duckduckgo.com/",
            params={"q": query, "format": "json", "no_html": 1},
            headers=HEADERS, timeout=TIMEOUT,
        )
        data = resp.json()
        results = []
        for topic in data.get("RelatedTopics", [])[:max_results]:
            if "Text" in topic:
                results.append({
                    "title": topic.get("Text", "")[:80],
                    "url": topic.get("FirstURL", ""),
                    "snippet": topic.get("Text", ""),
                })
        return results
    except Exception:
        return []


class GapAgent:
    """Validates that no adequate free solution exists for the problem."""

    def run(self, state: PipelineState):
        """Search for existing solutions and score the market gap."""
        problem = state.problem_title
        description = state.problem_description

        # ── Multi-query search ────────────────────────────────────
        search_queries = [
            f"{problem} free software tool",
            f"{problem} open source app",
            f"{problem} best tools 2025",
            f"alternative to {problem} free",
            f"{problem} github project",
        ]

        all_results = []
        for q in search_queries:
            results = ddg_search(q, max_results=5)
            all_results.extend(results)

        # Deduplicate by URL
        seen_urls = set()
        unique_results = []
        for r in all_results:
            if r["url"] and r["url"] not in seen_urls:
                seen_urls.add(r["url"])
                unique_results.append(r)

        # ── LLM Analysis ──────────────────────────────────────────
        search_summary = "\n".join(
            f"- {r['title']}: {r['snippet'][:120]}" for r in unique_results[:15]
        )

        prompt = f"""You are a market research analyst evaluating whether a software solution gap exists.

PROBLEM: {problem}
DETAILS: {description}
USER PAIN: {state.problem_user_pain}

Here are existing solutions found online:
{search_summary if search_summary else "(No relevant results found — this is a strong signal of a gap!)"}

Analyze the market and respond with a JSON object:
{{
  "existing_solutions": [
    {{"name": "Solution Name", "what_it_does": "brief description", "limitation": "why it doesn't fully solve the problem"}}
  ],
  "gap_score": 7.5,
  "gap_summary": "2-3 sentences explaining the opportunity. Why existing solutions fall short.",
  "worth_building": true,
  "recommended_differentiator": "What our prototype should do differently",
  "target_niche": "Who would benefit most from this"
}}

SCORING GUIDE for gap_score (0-10):
- 0-3: Saturated market, many good free solutions exist
- 4-6: Solutions exist but have significant limitations (price, complexity, privacy)
- 7-8: Clear gap — nothing free/good enough exists for this use case
- 9-10: No solution exists at all, massive unmet need

Be HONEST. If good solutions exist, say so. We only want to build things the world actually needs.
"""
        analysis = query_llm_json(prompt)

        if analysis.get("parse_error"):
            # Conservative fallback: assume moderate gap
            state.existing_solutions = []
            state.gap_score = 6.0
            state.gap_summary = f"Search found {len(unique_results)} potentially related results but could not fully analyze the competitive landscape. Proceeding with moderate confidence."
            state.market_validated = True
            return

        state.existing_solutions = analysis.get("existing_solutions", [])
        state.gap_score = float(analysis.get("gap_score", 5.0))
        state.gap_summary = analysis.get("gap_summary", "")
        state.market_validated = analysis.get("worth_building", True)

        # If gap score is very low, add a note but still proceed
        # (user can always stop the pipeline manually)
        if state.gap_score < 3.0:
            state.gap_summary += "\n⚠️ WARNING: Market appears saturated. Prototype may duplicate existing tools."
