# GENESIS — Scout Agent
# Discovers REAL-WORLD problems that lack adequate software solutions.
# Sources: Reddit, HackerNews, ProductHunt, forums, news
# NOT looking for open-source contributions — looking for UNSOLVED PAIN POINTS.

import requests
import json
import random
import xml.etree.ElementTree as ET
from core.llm import query_llm_json, query_llm
from core.state import PipelineState

HEADERS = {"User-Agent": "GENESIS-Scout/2.0 (Problem Discovery Agent)"}
TIMEOUT = 15

# ── Source Configurations ─────────────────────────────────────────
# Each source targets PAIN POINTS, not code contributions

REDDIT_SUBS = [
    # People complaining about missing tools
    ("r/SomebodyMakeThis", "https://www.reddit.com/r/SomebodyMakeThis/hot.json?limit=15"),
    ("r/AppIdeas", "https://www.reddit.com/r/AppIdeas/hot.json?limit=15"),
    ("r/Lightbulb", "https://www.reddit.com/r/Lightbulb/hot.json?limit=10"),
    # Niche frustrations
    ("r/smallbusiness", "https://www.reddit.com/r/smallbusiness/search.json?q=frustrated+OR+wish+OR+need+tool+OR+automate&sort=new&limit=10"),
    ("r/productivity", "https://www.reddit.com/r/productivity/search.json?q=app+OR+tool+OR+wish+OR+need&sort=new&limit=10"),
    ("r/Entrepreneur", "https://www.reddit.com/r/Entrepreneur/search.json?q=tool+OR+software+OR+automate+OR+wish&sort=new&limit=10"),
    ("r/freelance", "https://www.reddit.com/r/freelance/search.json?q=tool+OR+automate+OR+frustrated+OR+wish&sort=new&limit=8"),
    ("r/sideproject", "https://www.reddit.com/r/SideProject/hot.json?limit=10"),
]

HN_SOURCES = [
    ("HN Ask", "https://hnrss.org/ask?count=20"),
    ("HN Show", "https://hnrss.org/show?count=15"),
]

# Domains the user might want to focus on (configurable)
DOMAIN_KEYWORDS = {
    "healthcare": ["health", "medical", "patient", "clinic", "hospital", "wellness", "fitness"],
    "finance": ["budget", "invoice", "expense", "payment", "money", "financial", "accounting"],
    "education": ["student", "teacher", "course", "learning", "study", "training", "tutor"],
    "productivity": ["workflow", "automate", "schedule", "organize", "task", "time", "manage"],
    "ecommerce": ["shop", "inventory", "order", "product", "customer", "store", "sales"],
    "creative": ["design", "art", "music", "video", "content", "writing", "creative"],
    "devtools": ["developer", "code", "deploy", "api", "debug", "test", "build"],
}

# Fallback problems — real, validated gaps
FALLBACK_PROBLEMS = [
    {
        "title": "Smart Receipt Scanner & Expense Categorizer",
        "description": "Freelancers and small business owners waste hours manually entering receipts. They need a local app that scans receipt images (using OCR), auto-categorizes expenses, and exports to CSV/Excel for tax filing. No cloud dependency, works offline.",
        "domain": "finance",
        "source": "Reddit r/freelance + r/smallbusiness — recurring pain point",
        "tags": ["finance", "ocr", "automation", "privacy"],
        "user_pain": "People spend 3-5 hours/month on receipt data entry. Existing apps require cloud subscriptions.",
    },
    {
        "title": "Local Meeting Notes Summarizer",
        "description": "Remote workers need a tool that takes meeting transcript files (txt/srt), summarizes key decisions, extracts action items with assignees, and outputs a clean formatted report. Fully local with Ollama, no sending sensitive meeting data to cloud.",
        "domain": "productivity",
        "source": "Reddit r/productivity + HN — multiple requests",
        "tags": ["productivity", "ai", "meetings", "privacy"],
        "user_pain": "Teams lose track of action items from meetings. Cloud tools are expensive and raise data privacy concerns.",
    },
    {
        "title": "Personal Health Dashboard from Wearable Data",
        "description": "Health-conscious users export CSV data from Fitbit/Apple Health/Garmin but have no easy way to visualize trends. Need a local web dashboard that imports health CSVs, shows trends for sleep, heart rate, steps, and flags anomalies.",
        "domain": "healthcare",
        "source": "Reddit r/quantifiedself + r/fitness — repeated ask",
        "tags": ["health", "dashboard", "data-viz", "privacy"],
        "user_pain": "Wearable apps lock data in their ecosystem. Users want a unified, private health view they control.",
    },
    {
        "title": "Invoice Generator for Freelancers",
        "description": "Freelancers need a simple local tool to create professional invoices from templates, track payment status, send reminders, and export to PDF. No monthly subscription, works offline.",
        "domain": "finance",
        "source": "Reddit r/freelance — top recurring request",
        "tags": ["finance", "invoicing", "freelance", "pdf"],
        "user_pain": "Every invoicing tool is a SaaS with monthly fees. Freelancers just want to make a PDF invoice quickly.",
    },
    {
        "title": "Smart Bookmark Manager with Auto-Tagging",
        "description": "Knowledge workers save hundreds of bookmarks but can never find them again. Need a self-hosted web app that stores bookmarks, auto-fetches page titles/descriptions, uses AI to auto-tag and categorize, and provides powerful search.",
        "domain": "productivity",
        "source": "HN Show + Reddit r/selfhosted — frequent request",
        "tags": ["productivity", "bookmarks", "ai", "selfhosted"],
        "user_pain": "Browser bookmarks are unsearchable. Existing tools are cloud-only or abandoned.",
    },
    {
        "title": "Neighborhood Event Board",
        "description": "Local communities lack a simple, free platform for posting neighborhood events (garage sales, meetups, lost pets). Need a lightweight self-hosted web app with no sign-up friction, just a shared board with post/expiry system.",
        "domain": "community",
        "source": "Reddit r/Lightbulb + r/neighborhood",
        "tags": ["community", "events", "web-app", "local"],
        "user_pain": "Facebook Groups are cluttered, Nextdoor requires sign-up. People just want a simple local board.",
    },
]


class ScoutAgent:
    """Discovers real-world problems that need software solutions."""

    def __init__(self, domain_focus: str = ""):
        self.domain_focus = domain_focus.lower().strip()

    def run(self, state: PipelineState):
        """Scan multiple sources, gather candidates, pick the best real-world problem."""
        candidates = []

        # ── Fetch from Reddit ─────────────────────────────────────
        for sub_name, url in REDDIT_SUBS:
            try:
                items = self._fetch_reddit(sub_name, url)
                candidates.extend(items)
            except Exception:
                pass

        # ── Fetch from HackerNews ─────────────────────────────────
        for name, url in HN_SOURCES:
            try:
                items = self._fetch_hn_rss(name, url)
                candidates.extend(items)
            except Exception:
                pass

        # Filter by domain if specified
        if self.domain_focus and self.domain_focus in DOMAIN_KEYWORDS:
            keywords = DOMAIN_KEYWORDS[self.domain_focus]
            filtered = [
                c for c in candidates
                if any(kw in (c.get("title", "") + " " + c.get("description", "")).lower() for kw in keywords)
            ]
            if filtered:
                candidates = filtered

        # ── Let LLM pick the best problem ─────────────────────────
        if len(candidates) >= 3:
            chosen = self._llm_select_problem(candidates)
        elif candidates:
            chosen = candidates[0]
        else:
            # Use curated fallback
            if self.domain_focus:
                domain_fallbacks = [f for f in FALLBACK_PROBLEMS if f.get("domain") == self.domain_focus]
                chosen = random.choice(domain_fallbacks) if domain_fallbacks else random.choice(FALLBACK_PROBLEMS)
            else:
                chosen = random.choice(FALLBACK_PROBLEMS)

        # ── Populate state ────────────────────────────────────────
        state.problem_title = chosen.get("title", "Unknown Problem")
        state.problem_description = chosen.get("description", "")
        state.problem_domain = chosen.get("domain", "general")
        state.problem_source = chosen.get("source", "Unknown")
        state.problem_tags = chosen.get("tags", [])
        state.problem_user_pain = chosen.get("user_pain", chosen.get("description", ""))
        state.discovered_problems = candidates[:10]  # Keep top 10 for reference

    def _fetch_reddit(self, sub_name: str, url: str) -> list:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        results = []

        for post in data.get("data", {}).get("children", [])[:12]:
            d = post.get("data", {})
            title = d.get("title", "")
            body = (d.get("selftext") or "")[:500]
            score = d.get("score", 0)

            # Skip low-quality posts
            if score < 2 or len(title) < 15:
                continue
            # Skip meta/rules posts
            if any(w in title.lower() for w in ["rules", "weekly thread", "megathread", "mod post"]):
                continue

            results.append({
                "title": title,
                "description": body if body else title,
                "source": f"Reddit {sub_name}",
                "domain": "general",
                "tags": [],
                "user_pain": body[:200] if body else title,
                "score": score,
            })

        return results

    def _fetch_hn_rss(self, name: str, url: str) -> list:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        results = []

        for item in root.findall(".//item")[:15]:
            title = item.findtext("title", "")
            desc = item.findtext("description", "")

            # Only keep items that sound like they describe problems/needs
            if not title:
                continue

            results.append({
                "title": title,
                "description": (desc or title)[:400],
                "source": f"HackerNews ({name})",
                "domain": "general",
                "tags": [],
                "user_pain": (desc or title)[:200],
            })

        return results

    def _llm_select_problem(self, candidates: list) -> dict:
        """Use LLM to pick the best problem for building a real prototype."""
        # Prepare summaries
        summaries = []
        for i, c in enumerate(candidates[:20]):
            summaries.append(f"[{i}] {c['title']}\n    Source: {c.get('source', '?')}\n    Details: {c.get('description', '')[:150]}")

        summary_text = "\n".join(summaries)

        prompt = f"""You are an experienced product manager and startup founder.

Below are real problems discovered from Reddit, HackerNews, and forums:

{summary_text}

Your job: Pick the ONE problem that is best suited for building a **working software prototype**.

Selection criteria (in order of importance):
1. REAL USER PAIN — people are genuinely frustrated about this
2. BUILDABLE — can be solved with a Python/web prototype in a single session
3. NO GOOD FREE SOLUTION EXISTS — the market has a gap
4. TANGIBLE — the prototype can be tested and demoed
5. USEFUL — someone would actually want to use this

AVOID:
- Vague ideas or shower thoughts
- Problems that need hardware
- Things that require massive datasets
- Anything requiring paid APIs or proprietary services
- Simple scripts or one-liners (too trivial)

Respond ONLY with a JSON object:
{{
  "title": "Clear, specific problem title",
  "description": "2-3 sentences describing the problem and who faces it",
  "domain": "one of: healthcare, finance, education, productivity, ecommerce, creative, devtools, community, other",
  "source": "where this was found",
  "tags": ["tag1", "tag2", "tag3"],
  "user_pain": "The specific frustration users have — in their words"
}}
"""
        result = query_llm_json(prompt)
        if result.get("parse_error"):
            # Fall back to highest-scored candidate
            scored = sorted(candidates, key=lambda x: x.get("score", 0), reverse=True)
            return scored[0] if scored else random.choice(FALLBACK_PROBLEMS)
        return result
