@echo off
rem Runs the read-only ledger reconciliation for every company and logs the output.
setlocal
cd /d "%~dp0"
if not exist reports mkdir reports
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
(
  echo ==== blissone ====
  "%PY%" scripts\ledger_reconcile.py --env companies\blissone\.env --out reports\reconcile_blissone
  call echo exit code %%ERRORLEVEL%%
  echo ==== lendme ====
  "%PY%" scripts\ledger_reconcile.py --env companies\lendme\.env --out reports\reconcile_lendme
  call echo exit code %%ERRORLEVEL%%
  echo ==== done ====
) > reports\reconcile_run.log 2>&1
