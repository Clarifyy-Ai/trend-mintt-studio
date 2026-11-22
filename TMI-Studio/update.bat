@echo off
setlocal EnableExtensions
cd /d "%~dp0"
git -C "%~dp0" rev-parse --is-inside-work-tree >nul 2>&1
if not errorlevel 1 (
  git -C "%~dp0" pull --ff-only
  if errorlevel 1 (
    echo git pull failed. Fix the working tree and run update.bat again.
    exit /b 1
  )
)
if not exist .venv\Scripts\activate.bat (
  echo No virtual environment. Run setup.bat.
  exit /b 1
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
if errorlevel 1 exit /b 1
python -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
echo Update finished.
exit /b 0
