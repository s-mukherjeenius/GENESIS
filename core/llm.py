# GENESIS — Multi-Provider LLM Interface v4
# Auto-cascading: Groq → Gemini → Ollama
# Now with startup validation and proper Gemini model handling.

import requests
import json
import os
import time
from pathlib import Path

# Load .env
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent.parent / ".env")
except ImportError:
    _env_path = Path(__file__).parent.parent / ".env"
    if _env_path.exists():
        for line in _env_path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, val = line.split("=", 1)
                os.environ.setdefault(key.strip(), val.strip())

# ── Provider Config ────────────────────────────────────────────────
OLLAMA_URL   = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "")  # Auto-detected at startup from priority list

# ── Ollama model priority list ─────────────────────────────────────────────
# GENESIS picks the BEST model you have installed, in this order.
# Install any with: ollama pull <model-name>
#
# Tier 1 — Frontier (GPT-4o / Gemini 2.5 Pro level) — need ~19-40GB RAM
# Tier 2 — Powerful (Gemini 2.5 Flash level)         — need ~8-19GB RAM
# Tier 3 — Capable  (Gemini 1.5 Flash level)         — need ~4-8GB RAM
# Tier 4 — Fallback (already installed)              — any RAM
OLLAMA_MODEL_PRIORITY = [
    # ─── TIER 1: FRONTIER ─────────────────────────────────────────────────
    "deepseek-r1:70b",       # #1 reasoning. Rivals o1. ~40GB. RECOMMENDED if GPU available
    "llama3.3:70b",          # Meta flagship. Same quality as Groq key but 100% local
    "qwen2.5:72b",           # Alibaba 72B. Top multilingual leaderboards
    "qwen2.5-coder:32b",     # BEST code model at any size. Beats GPT-4o on coding. ~19GB
    "deepseek-r1:32b",       # Frontier reasoning at half the RAM. ~19GB
    # ─── TIER 2: POWERFUL ─────────────────────────────────────────────────
    "qwen2.5:32b",           # Strong general-purpose. ~19GB
    "mistral-small3.1:24b",  # Very capable Mistral. ~15GB
    "gemma3:27b",            # Google open-source. Strong at reasoning. ~16GB
    "phi4:14b",              # Microsoft Phi-4. Exceptional IQ for size. ~8GB
    "deepseek-r1:14b",       # Strong reasoning, light footprint. ~8GB
    "qwen2.5-coder:14b",     # Solid coder at 14B. ~8GB
    "qwen2.5:14b",           # Versatile 14B. ~8GB
    "llama3.2:11b",          # Meta 11B. Good all-rounder. ~6GB
    # ─── TIER 3: CAPABLE ──────────────────────────────────────────────────
    "deepseek-r1:8b",        # Distilled reasoning at 8B
    "qwen2.5-coder:7b",      # Already installed. Good baseline coder
    "deepseek-r1:7b",        # Reasoning distilled to 7B
    "qwen2.5:7b",            # Fast 7B general
    "llama3.2:3b",           # Tiny but functional. ~2GB
    "mistral:7b",            # Classic reliable fallback
]

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "")  # Auto-detected at startup

# Gemini model candidates — try in order until one works
# Priority: 2.5 series first (best), then 2.0/1.5 as quota fallbacks
GEMINI_MODEL_CANDIDATES = [
    "gemini-2.5-flash",           # Best: 10 RPM, 500 RPD, 1M context
    "gemini-2.5-flash-lite",      # Fastest: 15 RPM, 1000 RPD
    "gemini-2.5-pro",             # Most capable: 5 RPM, 100 RPD
    "gemini-2.0-flash",           # Fallback: 15 RPM, 1500 RPD, 1M context
    "gemini-2.0-flash-lite",      # Fallback lite: high throughput
    "gemini-1.5-flash",           # Legacy fallback: 15 RPM, 2M context window
    "gemini-1.5-flash-latest",    # Latest 1.5 flash alias
    "gemini-1.5-flash-8b",        # Smallest/fastest 1.5 variant
    "gemini-1.5-pro",             # 1.5 Pro: 2M context, lower RPM
]

_active_provider = None
_rate_limited_until = {}
_last_provider_used = "none"
_call_count = {"groq": 0, "gemini": 0, "ollama": 0}
_provider_health = {"groq": None, "gemini": None, "ollama": None}  # True/False/None


def _init_last_provider():
    global _last_provider_used
    chain = _get_provider_chain()
    for p in chain:
        if not _is_rate_limited(p):
            _last_provider_used = p
            return
    if chain:
        _last_provider_used = chain[0]


def _detect_provider() -> str:
    global _active_provider
    if _active_provider:
        return _active_provider
    if GROQ_API_KEY:
        _active_provider = "groq"
    elif GEMINI_API_KEY:
        _active_provider = "gemini"
    else:
        _active_provider = "ollama"
    return _active_provider


def get_provider_info() -> dict:
    provider = _detect_provider()
    chain = _get_provider_chain()
    fallbacks = [p for p in chain if p != provider]
    fb_str = f" → fallback: {' → '.join(fallbacks)}" if fallbacks else ""
    models = {"groq": GROQ_MODEL, "gemini": GEMINI_MODEL, "ollama": OLLAMA_MODEL}
    names = {"groq": "Groq Cloud", "gemini": "Google Gemini", "ollama": "Ollama (Local)"}
    return {
        "provider": f"{names.get(provider, '?')}{fb_str}",
        "model": models.get(provider, "?"),
        "cost": "Free",
        "chain": chain,
    }


def get_last_provider() -> str:
    return _last_provider_used


def get_call_stats() -> dict:
    return dict(_call_count)


def _is_rate_limited(provider: str) -> bool:
    until = _rate_limited_until.get(provider, 0)
    return time.time() < until


def _mark_rate_limited(provider: str, seconds: int = 90):
    _rate_limited_until[provider] = time.time() + seconds
    print(f"[LLM] ⚠️  {provider} rate-limited for {seconds}s")


def _get_provider_chain() -> list:
    chain = []
    if GROQ_API_KEY:
        chain.append("groq")
    if GEMINI_API_KEY:
        chain.append("gemini")
    chain.append("ollama")
    return chain


def _provider_display(provider: str) -> str:
    if provider == "groq":
        return f"Groq/{GROQ_MODEL}"
    elif provider == "gemini":
        return f"Gemini/{GEMINI_MODEL}"
    elif provider == "ollama":
        return f"Ollama/{OLLAMA_MODEL}"
    return provider


# ══════════════════════════════════════════════════════════════════
# STARTUP VALIDATION — test each provider and find working Gemini model
# ══════════════════════════════════════════════════════════════════

def validate_providers():
    """
    Called once at startup. Tests each provider with a tiny prompt.
    For Gemini, auto-discovers the correct model name.
    """
    global GEMINI_MODEL
    print("\n[LLM] ═══ Provider Validation ═══")

    # Test Groq
    if GROQ_API_KEY:
        try:
            r = _query_groq("Say OK", "", 0.1)
            _provider_health["groq"] = True
            print(f"[LLM] ✓ Groq/{GROQ_MODEL}: OK ({len(r)} chars)")
            time.sleep(2)  # Groq pacing
        except Exception as e:
            _provider_health["groq"] = False
            print(f"[LLM] ✗ Groq/{GROQ_MODEL}: {str(e)[:100]}")
    else:
        print("[LLM] · Groq: No API key")

    # Test Gemini — auto-detect working model
    if GEMINI_API_KEY:
        # If user set a specific model, try that first
        candidates = [GEMINI_MODEL] + GEMINI_MODEL_CANDIDATES if GEMINI_MODEL else GEMINI_MODEL_CANDIDATES
        # Remove dupes while keeping order
        seen = set()
        unique = []
        for m in candidates:
            if m and m not in seen:
                unique.append(m)
                seen.add(m)

        found = False
        for model in unique:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
                payload = {
                    "contents": [{"parts": [{"text": "Say OK"}]}],
                    "generationConfig": {"temperature": 0.1, "maxOutputTokens": 50},
                }
                resp = requests.post(url, json=payload, timeout=15)
                if resp.status_code == 200:
                    data = resp.json()
                    candidates_resp = data.get("candidates", [])
                    if candidates_resp:
                        text = candidates_resp[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                        GEMINI_MODEL = model
                        _provider_health["gemini"] = True
                        print(f"[LLM] ✓ Gemini/{model}: OK ({len(text)} chars)")
                        found = True
                        break
                    else:
                        print(f"[LLM] · Gemini/{model}: 200 but no candidates (safety filter?)")
                else:
                    err_body = resp.text[:150]
                    print(f"[LLM] · Gemini/{model}: HTTP {resp.status_code} — {err_body}")
            except Exception as e:
                print(f"[LLM] · Gemini/{model}: {str(e)[:100]}")

        if not found:
            _provider_health["gemini"] = False
            GEMINI_MODEL = GEMINI_MODEL_CANDIDATES[0]  # fallback name
            print(f"[LLM] ✗ Gemini: No working model found with this API key")
    else:
        print("[LLM] · Gemini: No API key")

    # Test Ollama — auto-detect best installed model
    global OLLAMA_MODEL
    try:
        r = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5)
        if r.status_code == 200:
            installed = {m["name"] for m in r.json().get("models", [])}
            # Also add base names without tags for matching
            installed_base = {n.split(":")[0] for n in installed}
            if not installed:
                _provider_health["ollama"] = False
                print("[LLM] ✗ Ollama: Running but no models installed")
                print("[LLM]   Recommended: ollama pull qwen2.5-coder:32b")
            else:
                # Pick the best available model from candidates
                chosen = None
                user_override = os.getenv("OLLAMA_MODEL", "")
                if user_override and (user_override in installed or user_override.split(":")[0] in installed_base):
                    chosen = user_override
                else:
                    for candidate in OLLAMA_MODEL_PRIORITY:
                        if candidate in installed:
                            chosen = candidate
                            break
                        # Try base name match: "deepseek-r1" → "deepseek-r1:latest"
                        base = candidate.split(":")[0]
                        for inst in installed:
                            if inst.split(":")[0] == base:
                                chosen = inst
                                break
                        if chosen:
                            break
                if not chosen:
                    chosen = sorted(installed)[0]  # anything installed beats nothing

                OLLAMA_MODEL = chosen
                _provider_health["ollama"] = True

                # Tier badge based on model size
                size_tag = chosen.split(":")[-1] if ":" in chosen else ""
                if any(x in size_tag for x in ["70b","72b","65b","32b","34b","30b"]):
                    tier = "Tier 1 🔥 Frontier"
                elif any(x in size_tag for x in ["14b","13b","11b","24b","27b"]):
                    tier = "Tier 2 ⚡ Powerful"
                elif any(x in size_tag for x in ["7b","8b","9b"]):
                    tier = "Tier 3 🟡 Capable"
                else:
                    tier = "Tier 3"

                print(f"[LLM] ✓ Ollama: {len(installed)} model(s) installed")
                print(f"[LLM]   → Selected: {chosen}  ({tier})")

                # Suggest upgrades if not at frontier tier
                is_frontier = any(x in chosen for x in ["70b","72b","32b","65b","34b"])
                if not is_frontier:
                    print(f"[LLM]   💡 Gemini 2.5 Flash quality: ollama pull qwen2.5-coder:32b  (~19GB)")
                    print(f"[LLM]   💡 GPT-4o quality:           ollama pull deepseek-r1:70b    (~40GB)")
        else:
            _provider_health["ollama"] = False
            OLLAMA_MODEL = OLLAMA_MODEL_PRIORITY[-1]
            print(f"[LLM] ✗ Ollama: HTTP {r.status_code}")
    except Exception:
        _provider_health["ollama"] = False
        OLLAMA_MODEL = OLLAMA_MODEL_PRIORITY[-1]
        print("[LLM] · Ollama: Not running (offline fallback unavailable)")

    # Summary
    healthy = [p for p, h in _provider_health.items() if h is True]
    print(f"[LLM] ═══ Healthy providers: {', '.join(healthy) or 'NONE'} ═══\n")
    return _provider_health


# ══════════════════════════════════════════════════════════════════
# MAIN QUERY FUNCTION
# ══════════════════════════════════════════════════════════════════

def query_llm(prompt: str, system: str = "", temperature: float = 0.4, max_retries: int = 2) -> str:
    global _last_provider_used
    chain = _get_provider_chain()
    last_error = ""
    errors_by_provider = {}

    for provider in chain:
        # Skip rate-limited
        if _is_rate_limited(provider):
            remaining = int(_rate_limited_until.get(provider, 0) - time.time())
            print(f"[LLM] Skipping {_provider_display(provider)} (rate-limited, {remaining}s left)")
            continue

        # Skip providers that failed validation (unless they're the only option)
        if _provider_health.get(provider) is False and any(
            _provider_health.get(p) is True and not _is_rate_limited(p)
            for p in chain if p != provider
        ):
            print(f"[LLM] Skipping {_provider_display(provider)} (failed health check)")
            continue

        for attempt in range(max_retries + 1):
            try:
                print(f"[LLM] → {_provider_display(provider)} (attempt {attempt+1}/{max_retries+1})")
                t0 = time.time()

                result = _call_provider(provider, prompt, system, temperature)

                elapsed = time.time() - t0
                _last_provider_used = provider
                _call_count[provider] = _call_count.get(provider, 0) + 1
                print(f"[LLM] ✓ {_provider_display(provider)} [{elapsed:.1f}s, {len(result)} chars]")

                if provider == "groq":
                    time.sleep(2.0)

                return result

            except Exception as e:
                err = str(e)
                last_error = err
                errors_by_provider[provider] = err[:200]
                elapsed = time.time() - t0

                # Rate limit detection
                if any(s in err.lower() for s in [
                    "429", "too many requests", "rate_limit", "rate limit",
                    "resource exhausted", "quota", "resource_exhausted",
                ]):
                    _mark_rate_limited(provider, 90)
                    break

                print(f"[LLM] ✗ {_provider_display(provider)} [{elapsed:.1f}s]: {err[:120]}")

                if attempt < max_retries:
                    wait = 3 * (attempt + 1)
                    print(f"[LLM]   Retry in {wait}s...")
                    time.sleep(wait)
                    continue

                print(f"[LLM] ✗ {_provider_display(provider)} exhausted {max_retries+1} attempts")
                break

    summary = " | ".join(f"{p}: {e[:80]}" for p, e in errors_by_provider.items())
    print(f"[LLM] ❌ ALL FAILED: {summary}")
    _last_provider_used = "FAILED"
    return f"ERROR: All LLM providers failed. {summary}"


def _call_provider(provider, prompt, system, temperature):
    if provider == "groq":
        return _query_groq(prompt, system, temperature)
    elif provider == "gemini":
        return _query_gemini(prompt, system, temperature)
    elif provider == "ollama":
        return _query_ollama(prompt, system, temperature)
    raise ValueError(f"Unknown: {provider}")


def _query_groq(prompt, system, temperature):
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    # Cap tokens to avoid Groq context window errors on large prompts
    max_tok = 4096 if len(prompt) > 8000 else 8000
    payload = {"model": GROQ_MODEL, "messages": messages, "temperature": temperature, "max_tokens": max_tok}
    resp = requests.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=payload, timeout=90)
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"].strip()


def _query_gemini(prompt, system, temperature):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    full_prompt = f"{system}\n\n{prompt}" if system else prompt
    payload = {
        "contents": [{"parts": [{"text": full_prompt}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 8000},
    }
    resp = requests.post(url, json=payload, timeout=120)
    resp.raise_for_status()
    data = resp.json()
    candidates = data.get("candidates", [])
    if not candidates:
        # Check for safety block
        block_reason = data.get("promptFeedback", {}).get("blockReason", "")
        if block_reason:
            raise ValueError(f"Gemini safety block: {block_reason}")
        raise ValueError(f"Gemini: no candidates in response")
    parts = candidates[0].get("content", {}).get("parts", [])
    if not parts:
        raise ValueError(f"Gemini: empty parts")
    return parts[0].get("text", "").strip()


def _query_ollama(prompt, system, temperature):
    payload = {
        "model": OLLAMA_MODEL, "messages": [], "stream": False,
        "options": {"temperature": temperature, "num_predict": 6000},
    }
    if system:
        payload["messages"].append({"role": "system", "content": system})
    payload["messages"].append({"role": "user", "content": prompt})
    resp = requests.post(f"{OLLAMA_URL}/api/chat", json=payload, timeout=300)
    resp.raise_for_status()
    return resp.json().get("message", {}).get("content", "").strip()


def query_llm_json(prompt, system="", temperature=0.3):
    raw = query_llm(prompt, system=system, temperature=temperature)
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        start = 1
        end = len(lines)
        for i in range(len(lines) - 1, 0, -1):
            if lines[i].strip().startswith("```"):
                end = i
                break
        cleaned = "\n".join(lines[start:end]).strip()
    try:
        parsed = json.loads(cleaned)
        # LLMs sometimes return a JSON array instead of an object.
        # Every caller expects a dict, so wrap lists defensively.
        if isinstance(parsed, list):
            return {"items": parsed}
        if not isinstance(parsed, dict):
            return {"raw": parsed}
        return parsed
    except json.JSONDecodeError:
        pass
    for sc, ec in [("{", "}"), ("[", "]")]:
        idx = cleaned.find(sc)
        if idx >= 0:
            depth = 0
            for i in range(idx, len(cleaned)):
                if cleaned[i] == sc: depth += 1
                elif cleaned[i] == ec: depth -= 1
                if depth == 0:
                    try:
                        parsed = json.loads(cleaned[idx:i + 1])
                        if isinstance(parsed, list):
                            return {"items": parsed}
                        if not isinstance(parsed, dict):
                            return {"raw": parsed}
                        return parsed
                    except json.JSONDecodeError: break
    return {"raw": raw, "parse_error": True}
