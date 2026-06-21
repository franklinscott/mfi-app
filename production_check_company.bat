@echo off
cd /d "%~dp0"
if "%~1"=="" (
  echo Usage: production_check_company.bat companies\adom\.env
  pause
  exit /b 1
)
set MFI_ENV_FILE=%~1
".venv\Scripts\python.exe" scripts\production_check.py
pause
