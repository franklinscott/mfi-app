@echo off
cd /d "%~dp0"
set FLASK_ENV=production
set APP_HOST=0.0.0.0
set APP_PORT=5000
set APP_HTTPS=False
set USE_WAITRESS=True
set FLASK_DEBUG=False
echo Starting MicroFinance office server (Waitress, production)...
echo Local:  http://127.0.0.1:5000
echo Phones/PCs on same Wi-Fi: use this computer's IP address, port 5000.
".venv\Scripts\python.exe" run.py
pause
