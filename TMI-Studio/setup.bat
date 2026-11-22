@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY_LAUNCH="
where py >nul 2>&1 && set "PY_LAUNCH=py -3.11"
if not defined PY_LAUNCH (
  where uv >nul 2>&1 && set "PY_LAUNCH=uv run --no-project --python 3.11 python"
)
if not defined PY_LAUNCH (
  echo Python 3.11 was not found. Install it from python.org or run: uv python install 3.11
  exit /b 1
)

%PY_LAUNCH% -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 11) else 1)"
if errorlevel 1 (
  echo Exactly Python 3.11 is required. Install it, then run this file again.
  exit /b 1
)

%PY_LAUNCH% -m venv .venv
if errorlevel 1 exit /b 1
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
if errorlevel 1 exit /b 1
python -m pip install -r requirements.txt
if errorlevel 1 (
  where uv >nul 2>&1
  if errorlevel 1 exit /b 1
  echo Standard pip TLS failed; retrying with the Windows certificate store.
  uv --system-certs pip install --python .venv\Scripts\python.exe -r requirements.txt
  if errorlevel 1 exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
  echo FFmpeg was not found on PATH. Install FFmpeg and open a new terminal.
  exit /b 1
)
where ffprobe >nul 2>&1
if errorlevel 1 (
  echo ffprobe was not found on PATH. It ships with FFmpeg.
  exit /b 1
)

if not exist .env copy /Y .env.example .env
if not exist data mkdir data
python -m tmi doctor
if errorlevel 1 (
  echo Environment validation failed. See docs\TROUBLESHOOTING.md.
  exit /b 1
)
echo Setup finished. Start the desk with run_tmi.bat
exit /b 0
