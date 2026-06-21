@echo off
if "%~1"=="" (
  echo Usage:
  echo   uninstall_company_startup_task.bat blissone
  echo   uninstall_company_startup_task.bat lendme
  echo Run as Administrator.
  pause
  exit /b 1
)
schtasks /Delete /TN "MFI_%~1" /F
pause
