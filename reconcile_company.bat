@echo off
rem Read-only ledger reconciliation for one company.
rem Usage: reconcile_company.bat companies\lendme\.env
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  echo Usage: reconcile_company.bat companies\lendme\.env
  exit /b 2
)
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" scripts\ledger_reconcile.py --env "%~1"
exit /b %ERRORLEVEL%
