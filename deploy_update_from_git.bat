@echo off
setlocal
cd /d "%~dp0"

git pull
if errorlevel 1 exit /b 1

if exist ".venv\Scripts\pip.exe" (
  ".venv\Scripts\pip.exe" install -r requirements.txt
) else (
  pip install -r requirements.txt
)

echo.
echo Update complete. Restart the running company app windows/services.
