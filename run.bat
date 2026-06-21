@echo off
cd /d "%~dp0"
echo Starting MicroFinance App...
echo Open http://127.0.0.1:5000 in your browser
echo Other computers/phones on the same Wi-Fi can use http://YOUR-PC-IP:5000
echo Press Ctrl+C to stop
".venv\Scripts\python.exe" run.py
pause
