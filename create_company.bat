@echo off
cd /d "%~dp0"
if "%~1"=="" (
  echo Usage:
  echo   create_company.bat "Company Name" CODE PORT
  echo Example:
  echo   create_company.bat "Adom Micro Credit" ADOM 5010
  pause
  exit /b 1
)
set COMPANY_NAME=%~1
set COMPANY_CODE=%~2
set COMPANY_PORT=%~3
if "%COMPANY_CODE%"=="" set COMPANY_CODE=%~1
if "%COMPANY_PORT%"=="" set COMPANY_PORT=5000
".venv\Scripts\python.exe" scripts\create_company.py --name "%COMPANY_NAME%" --code "%COMPANY_CODE%" --port %COMPANY_PORT%
pause
