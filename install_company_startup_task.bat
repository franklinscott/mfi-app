@echo off
cd /d "%~dp0"
if "%~1"=="" (
  echo Usage:
  echo   install_company_startup_task.bat blissone
  echo   install_company_startup_task.bat lendme
  echo Run as Administrator.
  pause
  exit /b 1
)
set COMPANY=%~1
set SCRIPT=%CD%\companies\%COMPANY%\start_%COMPANY%.bat
if not exist "%SCRIPT%" (
  echo Start script not found: %SCRIPT%
  pause
  exit /b 1
)
schtasks /Create /TN "MFI_%COMPANY%" /TR "\"%SCRIPT%\"" /SC ONSTART /RL HIGHEST /F
echo Startup task installed: MFI_%COMPANY%
pause
