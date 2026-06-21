@echo off
cd /d "%~dp0"
if "%~1"=="" (
  echo Drag a .bak file onto this script, or run:
  echo verify_backup.bat backups\MFI_YYYYMMDD_HHMMSS.bak
  pause
  exit /b 1
)
echo Verifying backup restore: %~1
".venv\Scripts\python.exe" scripts\restore_verify.py "%~1"
pause
