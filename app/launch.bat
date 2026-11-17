@echo off
REM supervisor (app\supervisor.py), which provisions the venv, then owns the app server (serve.py --worker on 8770), the trader
REM (trader.py --loop) and the IBKR gateway under it, keeps their rolling logs under .local\logs, follows origin through the gate,
REM and answers on http://<machine>:8700/ with everything it knows. `python app\supervisor.py --install-service` makes this the
REM supervisor exits 3 when a landed pull changed its own file or when POST /restart was asked (from the laptop, from the page), and
REM the loop starts it again at once; any other exit is started again after ten seconds; a stop (Ctrl-C, --stop) leaves the flag
REM .local\supervisor\stop and the loop ends. Double-click launch.bat to start over. Its run is said: --run.
cd /d "%~dp0.."
:again
if exist ".local\supervisor\stop" del ".local\supervisor\stop"
".venv\Scripts\python.exe" "app\supervisor.py" --run
set CODE=%ERRORLEVEL%
if exist ".local\supervisor\stop" goto end
if "%CODE%"=="3" goto again
echo the supervisor exited with %CODE% - starting it again in 10 s (close this window to stop)
timeout /t 10 /nobreak >nul
goto again
:end
echo the supervisor was stopped
