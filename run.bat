@echo off
cd /d "%~dp0"

echo.
echo  ============================================================
echo   GENESIS v2 - Problem Discovery and Prototyping Engine
echo  ============================================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Python not found. Install Python 3.10+ and add to PATH.
    pause
    exit /b 1
)

echo  Python found:
python --version
echo.

:: ── API Keys ──────────────────────────────────────────────────────
if defined GROQ_API_KEY (
    echo  [LLM] GROQ_API_KEY found          ^| Primary: Llama 3.3 70B ^(cloud, fast^)
) else (
    echo  [LLM] No GROQ_API_KEY ^(optional^)   ^| FREE key at https://console.groq.com
)

if defined GEMINI_API_KEY (
    echo  [LLM] GEMINI_API_KEY found         ^| Fallback: Gemini cascade ^(9 models^)
) else (
    echo  [LLM] No GEMINI_API_KEY ^(optional^) ^| FREE key at https://aistudio.google.com
)

:: ── Ollama ────────────────────────────────────────────────────────
echo.
where ollama >nul 2>&1
if errorlevel 1 (
    echo  [OLLAMA] Not installed. Get it at https://ollama.ai
    echo           Ollama is the offline fallback - install it for resilience.
    goto :skip_ollama_check
)

:: Start Ollama service silently
start /B ollama serve >nul 2>&1
timeout /t 2 /nobreak >nul

echo  [OLLAMA] Checking installed models...
:: Get installed model list
set "HAVE_FRONTIER="
ollama list 2>nul | findstr /i "deepseek-r1:70b deepseek-r1:32b qwen2.5-coder:32b llama3.3:70b qwen2.5:72b" >nul 2>&1
if not errorlevel 1 (
    set "HAVE_FRONTIER=1"
)

if defined HAVE_FRONTIER (
    echo  [OLLAMA] Frontier-class model detected!
    echo           GENESIS will use it as a GPT-4o / Gemini 2.5 Pro level fallback.
) else (
    :: Check if they have anything at all
    for /f "tokens=*" %%i in ('ollama list 2^>nul ^| findstr /v "NAME" ^| findstr /v "^$"') do (
        set "HAS_ANY_MODEL=1"
    )
    echo.
    echo  [OLLAMA] No frontier model found. Current model is basic quality.
    echo.
    echo  ============================================================
    echo   UPGRADE YOUR LOCAL AI  ^(one command, runs 100%% offline^)
    echo  ============================================================
    echo.
    echo   OPTION A ^(Recommended^) - Gemini 2.5 Flash quality, ~19GB:
    echo     ollama pull qwen2.5-coder:32b
    echo.
    echo   OPTION B - GPT-4o / Gemini 2.5 Pro quality, ~40GB:
    echo     ollama pull deepseek-r1:70b
    echo.
    echo   OPTION C - Best reasoning model, ~40GB:
    echo     ollama pull llama3.3:70b
    echo.
    echo   OPTION D - If you have ^<12GB RAM, still great for 8GB:
    echo     ollama pull phi4:14b
    echo.

    :: Offer to auto-pull if no Groq/Gemini key is set either
    if not defined GROQ_API_KEY (
        if not defined GEMINI_API_KEY (
            echo  No cloud API keys detected. Without a good local model, output quality
            echo  will be limited. Auto-pull qwen2.5-coder:32b? ^(requires ~19GB free space^)
            echo.
            set /p "PULL_NOW=  Pull qwen2.5-coder:32b now? [y/N]: "
            if /i "%PULL_NOW%"=="y" (
                echo.
                echo  Pulling qwen2.5-coder:32b... ^(this may take 10-30 min on first run^)
                ollama pull qwen2.5-coder:32b
                echo  Done! GENESIS will now use qwen2.5-coder:32b as its local engine.
            )
        )
    )
    echo  ============================================================
    echo.
)

:skip_ollama_check

:: ── Dependencies ──────────────────────────────────────────────────
echo  Installing dependencies...
python -m pip install -r requirements.txt --quiet 2>nul
python -m pip install ddgs --quiet 2>nul
echo  Done.
echo.

if not exist "output" mkdir output

start /B cmd /c "timeout /t 3 /nobreak >nul && start http://localhost:8000"

echo  ============================================================
echo   GENESIS starting on http://localhost:8000
echo   Press Ctrl+C to stop
echo  ============================================================
echo.

python main.py

pause
