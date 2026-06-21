@echo off
cd /d "%~dp0"
echo Creating MicroFinance database backup...
".venv\Scripts\python.exe" scripts\backup_db.py --out-dir backups
pause
