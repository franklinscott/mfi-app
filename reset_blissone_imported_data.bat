@echo off
cd /d "%~dp0"
echo This will wipe imported operational data from BLISS ONE database only.
echo It preserves users, company profile, programs, chart of accounts, and banks.
echo.
echo Preview first:
".venv\Scripts\python.exe" reset_imported_data.py --company blissone --low-memory
if errorlevel 1 pause & exit /b 1
echo.
set /p CONFIRM=Type WIPE_IMPORTED_DATA to apply reset: 
if /I not "%CONFIRM%"=="WIPE_IMPORTED_DATA" (
  echo Cancelled.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" reset_imported_data.py --company blissone --low-memory --apply --confirm WIPE_IMPORTED_DATA --no-backup
pause
