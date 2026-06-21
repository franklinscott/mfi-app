@echo off
setlocal
cd /d "%~dp0"

if "%~1"=="" (
  echo Usage: start_cloud_company.bat companies\blissone\.env.cloud
  echo Example: start_cloud_company.bat companies\lendme\.env.cloud
  exit /b 1
)

set "MFI_ENV_FILE=%~1"
set "USE_WAITRESS=True"

if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" run.py
) else (
  python run.py
)
