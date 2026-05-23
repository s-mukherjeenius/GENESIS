# GENESIS v2 — Autonomous Problem Discovery & Prototyping Engine

> An AI agent that autonomously discovers real-world problems people face, checks if adequate solutions exist, researches the problem space, and builds a working software prototype — all using **100% free** tools.

---

## What It Does (and What Changed from v1)

**v1** (old): Found open-source GitHub issues and built CLI tools for them. Useful to no one.

**v2** (new): Discovers **real unsolved problems** people complain about on Reddit, HackerNews, and forums → validates that **no good free solution exists** → researches the problem deeply → designs and builds a **usable prototype** you can test and deploy.

### The 6-Stage Pipeline

```
 🔭 SCOUT → 🔍 GAP ANALYSIS → 🔬 RESEARCH → 📐 ARCHITECT → 🔨 BUILDER → 🧪 TESTER
```

1. **Scout** — Scans Reddit (r/SomebodyMakeThis, r/AppIdeas, r/smallbusiness, etc.), HackerNews, and forums for real pain points
2. **Gap Analysis** — Searches DuckDuckGo, ProductHunt, GitHub, AlternativeTo to check if solutions already exist. Scores the market gap 0-10.
3. **Research** — Deep-dives into the problem: user personas, requirements, constraints, technical approach
4. **Architect** — Designs the solution: tech stack, file structure, architecture plan
5. **Builder** — Generates complete, working prototype code (web app, CLI tool, API, or dashboard)
6. **Tester** — Validates syntax, checks imports, does LLM logic review, generates README and deployment guide

## 100% Free Stack

| Component | Tool | Cost |
|-----------|------|------|
| LLM (Primary) | **Ollama** (local) | Free |
| LLM (Fallback 1) | **Groq API** | Free tier |
| LLM (Fallback 2) | **Google Gemini** | Free tier |
| Web Search | **DuckDuckGo** | Free, no API key |
| Problem Discovery | **Reddit + HN RSS** | Free |
| Backend | **FastAPI + Uvicorn** | Free |
| Frontend | **Vanilla HTML/CSS/JS + WebSocket** | Free |

## Quick Start

### Option A: Local LLM (Ollama — recommended)

```bash
# 1. Install Ollama: https://ollama.ai
# 2. Pull a model
ollama pull qwen2.5-coder:7b

# 3. Double-click run.bat (Windows) or:
pip install -r requirements.txt
python main.py

# 4. Open http://localhost:8000
```

### Option B: Cloud LLM (if no GPU / Ollama too slow)

```bash
# Groq (fastest free option)
set GROQ_API_KEY=gsk_your_key_here    # Get free key: https://console.groq.com

# OR Gemini (most generous free tier)
set GEMINI_API_KEY=your_key_here       # Get free key: https://aistudio.google.com/apikey

pip install -r requirements.txt
python main.py
```

The system auto-detects: tries Ollama first → Groq → Gemini.

## What You Get

Each run produces a complete prototype in `output/<project-name>/`:

```
output/
└── smart-receipt-scanner_a1b2c3d4/
    ├── main.py                  # Working entry point
    ├── templates/index.html     # Web interface (if web app)
    ├── requirements.txt         # Dependencies
    ├── README.md                # How to run the prototype
    ├── GENESIS_REPORT.md        # Full research + gap analysis report
    └── genesis_manifest.json    # Metadata
```

You can:
- **Run** the prototype directly from the GENESIS dashboard (▶ Run button)
- **Test** it with pytest (🧪 Test button)
- **Edit** any file in the built-in code editor
- **Deploy** it to Render, Railway, or any free cloud host

## Configuration

```bash
# Environment variables (all optional)
OLLAMA_URL=http://localhost:11434     # Ollama endpoint
OLLAMA_MODEL=qwen2.5-coder:7b        # Ollama model
GROQ_API_KEY=gsk_...                  # Groq free API key
GROQ_MODEL=llama-3.1-70b-versatile   # Groq model
GEMINI_API_KEY=...                    # Gemini free API key
GEMINI_MODEL=gemini-2.0-flash        # Gemini model
```

## Architecture

```
main.py (FastAPI)
├── core/
│   ├── llm.py          # Multi-provider LLM (Ollama/Groq/Gemini)
│   ├── state.py         # Pipeline state dataclass
│   └── supervisor.py    # 6-stage orchestrator
├── agents/
│   ├── scout_agent.py   # Problem discovery (Reddit, HN, forums)
│   ├── gap_agent.py     # Market gap analysis (DuckDuckGo)
│   ├── research_agent.py # Deep problem research
│   ├── architect_agent.py # Solution design
│   ├── builder_agent.py  # Code generation
│   └── tester_agent.py   # Validation & documentation
├── ui/templates/
│   └── index.html       # Real-time dashboard
└── output/              # Generated prototypes
```

## License

MIT — build whatever you want.
