@echo off
cd /d "%~dp0"
echo This applies performance indexes to the database selected by .env
echo (or by MFI_ENV_FILE if you set it). Run outside office peak hours.
".venv\Scripts\python.exe" scripts\apply_indexes.py %*
pause
