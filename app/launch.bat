@echo off
REM supervisor (app\supervisor.py), which provisions the venv, then owns the app server (serve.py --worker on 8770), the trader
REM (trader.py --loop) and the IBKR gateway under it, keeps their rolling logs under .local\logs, follows origin through its gate,
REM and answers on http://<machine>:8700/ with everything it knows. `python app\supervisor.py --install-service` makes this run at logon.
cd /d "%~dp0.."
".venv\Scripts\python.exe" "app\supervisor.py"
