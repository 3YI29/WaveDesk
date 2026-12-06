@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0data\tmp" mkdir "%~dp0data\tmp"
set "TEMP=%~dp0data\tmp"
set "TMP=%TEMP%"
set "PIP_CACHE_DIR=%~dp0data\pip_cache"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>&1 && goto check_deps
)
set "WD_PY=%~dp0runtime\python\python.exe"
if exist "%WD_PY%" (
    "%WD_PY%" -m venv .venv
    goto check_deps
)
where py >nul 2>&1
if not errorlevel 1 (
    py -3 -m venv .venv
    if not errorlevel 1 goto check_deps
)
where python >nul 2>&1
if not errorlevel 1 (
    python -m venv .venv
    if not errorlevel 1 goto check_deps
)
echo Install Python 3.10 or newer to start WaveDesk.
goto fail

:check_deps
if not exist ".venv\Scripts\python.exe" goto fail
if /i "%~1"=="--desktop-install" (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto fail
    exit /b 0
)
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, pandas, numpy, yfinance, exchange_calendars, tzdata, yaml, websockets, requests, socks; assert tuple(map(int, uvicorn.__version__.split('.')[:2])) >= (0, 55)" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -m backend.launch
if errorlevel 1 goto fail
exit /b 0

:fail
echo WaveDesk could not start. See the error above.
if /i not "%~1"=="--desktop-install" pause
exit /b 1
