@echo off
cd /d "%~dp0"
set FLASK_ENV=production
set APP_HOST=0.0.0.0
set APP_PORT=5443
set APP_HTTPS=True
set USE_WAITRESS=False
echo Starting MicroFinance with HTTPS for phone camera capture...
echo Local:  https://127.0.0.1:5443
echo Phones on same Wi-Fi: https://YOUR-PC-IP:5443
echo The browser may show a certificate warning. Accept it only on your office network.
".venv\Scripts\python.exe" run.py
pause
