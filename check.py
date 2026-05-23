"""
GENESIS v2 — System Check
Run this to verify your setup before starting GENESIS.
"""
import sys
import os

def check():
    print("\n" + "=" * 55)
    print("  GENESIS v2 — System Check")
    print("=" * 55 + "\n")

    all_ok = True

    # Python version
    v = sys.version_info
    if v.major >= 3 and v.minor >= 10:
        print(f"  ✅ Python {v.major}.{v.minor}.{v.micro}")
    else:
        print(f"  ❌ Python {v.major}.{v.minor}.{v.micro} — need 3.10+")
        all_ok = False

    # Required packages
    required = ["fastapi", "uvicorn", "requests", "jinja2"]
    for pkg in required:
        try:
            __import__(pkg)
            print(f"  ✅ {pkg}")
        except ImportError:
            print(f"  ❌ {pkg} — pip install {pkg}")
            all_ok = False

    # DuckDuckGo search
    try:
        from duckduckgo_search import DDGS
        print("  ✅ duckduckgo-search")
    except ImportError:
        print("  ⚠️  duckduckgo-search — pip install duckduckgo-search (needed for gap analysis)")

    # LLM providers
    print("\n  LLM Providers:")

    # Ollama
    try:
        import requests as req
        r = req.get("http://localhost:11434/api/tags", timeout=3)
        models = [m["name"] for m in r.json().get("models", [])]
        print(f"  ✅ Ollama — {len(models)} models: {', '.join(models[:5])}")
    except Exception:
        print("  ⚠️  Ollama — not running (start with: ollama serve)")

    # Groq
    key = os.getenv("GROQ_API_KEY", "")
    if key:
        print(f"  ✅ Groq API key set ({key[:8]}...)")
    else:
        print("  ⚠️  Groq — GROQ_API_KEY not set (free: https://console.groq.com)")

    # Gemini
    key = os.getenv("GEMINI_API_KEY", "")
    if key:
        print(f"  ✅ Gemini API key set ({key[:8]}...)")
    else:
        print("  ⚠️  Gemini — GEMINI_API_KEY not set (free: https://aistudio.google.com/apikey)")

    print()
    if all_ok:
        print("  🎉 All good! Run: python main.py")
    else:
        print("  ⚠️  Fix the issues above, then run: python main.py")
    print()


if __name__ == "__main__":
    check()
