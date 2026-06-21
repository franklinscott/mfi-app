@echo off
cd /d "%~dp0"
echo Running MicroFinance production readiness checks...
".venv\Scripts\python.exe" scripts\production_check.py
pause
