@echo off
setlocal EnableExtensions
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat (
  echo Run setup.bat first.
  exit /b 1
)
call .venv\Scripts\activate.bat
set "PYTHONPATH=%~dp0"
if "%~1"=="" (
  python -m tmi web
) else (
  python -m tmi %*
)
exit /b %ERRORLEVEL%
