@echo off
rem Double-click to start Ambient Sync on Windows.
cd /d "%~dp0"
if not exist .venv (
  echo First run: setting things up, this takes a minute...
  py -3 -m venv .venv || python -m venv .venv || (echo Install Python 3.10+ from python.org first & pause & exit /b 1)
  .venv\Scripts\python -m pip install --upgrade pip >nul
  .venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
)
.venv\Scripts\python ambient.py %*
pause
