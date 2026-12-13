@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "PY_CMD="
set "PY_ARGS="
if defined COLORFORGE_PYTHON (
    set "PY_CMD=%COLORFORGE_PYTHON%"
) else if exist ".venv\Scripts\python.exe" (
    set "PY_CMD=.venv\Scripts\python.exe"
) else if exist "venv\Scripts\python.exe" (
    set "PY_CMD=venv\Scripts\python.exe"
) else (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PY_CMD=python"
    ) else (
        py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
        if not errorlevel 1 (
            set "PY_CMD=py"
            set "PY_ARGS=-3"
        )
    )
)

if not defined PY_CMD (
    echo [Error] Python 3.12+ not found. Please install Python 3.12+ or activate a virtual environment.
    pause
    exit /b 1
)

"%PY_CMD%" %PY_ARGS% -X utf8 -m app.launcher %*
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [Error] Launcher exited with code %EXIT_CODE%.
    pause
)

exit /b %EXIT_CODE%
