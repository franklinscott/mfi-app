@echo off
cd /d "%~dp0\..\.."
set MFI_ENV_FILE=companies\lendme\.env
set USE_WAITRESS=True
echo Starting LENDME on http://127.0.0.1:5020
if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment not found. Run setup/install first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" run.py
pause
