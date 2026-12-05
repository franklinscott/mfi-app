@echo off
cd /d "%~dp0"
echo Emergency password reset for the database selected by .env
echo (or by MFI_ENV_FILE if you set it).
echo Usage: reset_password.bat --list
echo        reset_password.bat admin --generate
".venv\Scripts\python.exe" reset_user_password.py %*
pause
