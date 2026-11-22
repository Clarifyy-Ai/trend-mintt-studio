@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment missing. Run setup.bat first.
  exit /b 1
)
".venv\Scripts\python.exe" tools\run_tests_windows.py
exit /b %errorlevel%
