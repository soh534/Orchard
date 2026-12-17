@echo off
REM Orchard's starter: double-click it, or let the Startup shortcut run it (python app\supervisor.py --install-service). The first time, it
REM makes .venv, Orchard's own Python, of the version .python-version names, or says which Python to get and stops. Then it runs the
REM supervisor (app\supervisor.py --run), which installs what requirements.txt names and starts and keeps everything else, each with its
REM own log under .local\logs, its page at http://localhost:8700/. THE KEEPER: a loop - the supervisor exits 3 when code it loaded changed or a
REM restart was asked: started again at once; 4 when it stopped on what a retry cannot mend, said above it: the window waits; any other exit:
REM again after ten seconds; a stop (Ctrl-C, --stop) leaves .local\supervisor\stop and the loop ends. A RUNNING KEEPER READS THIS FILE ON
REM FROM A BYTE OFFSET: the line after the supervisor's starts at byte 1321, and the labels again and end stand, in every version (the
REM supervisor's rig holds both). CRLF + ASCII ONLY (2026-08-30): bare-LF endings made cmd eat leading characters; .gitattributes pins it.
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" goto make
:again
if exist ".local\supervisor\stop" del ".local\supervisor\stop"
".venv\Scripts\python.exe" "app\supervisor.py" --run
set CODE=%ERRORLEVEL%
if exist ".local\supervisor\stop" goto end
if "%CODE%"=="3" goto again
if "%CODE%"=="4" goto halt
echo the supervisor exited with %CODE% - starting it again in 10 s (close this window to stop)
timeout /t 10 /nobreak >nul
goto again
:make
set /p PYV=<".python-version"
echo Making Orchard's own Python %PYV% in the folder .venv (about 10 s) ...
py -%PYV% -m venv .venv >nul 2>&1
if not exist ".venv\Scripts\python.exe" python -c "import sys; sys.exit(not sys.version.startswith('%PYV%.'))" >nul 2>&1 && python -m venv .venv
if not exist ".venv\Scripts\python.exe" goto nopython
goto again
:nopython
echo Orchard runs on Python %PYV% (64-bit), and this computer has none: get it at https://www.python.org/downloads/ (the Windows
echo installer), then double-click launch.bat again.
:halt
echo Orchard has stopped: the lines above say why, and starting it again would not mend it. Close this window when you have read them.
pause >nul
goto :eof
:end
echo the supervisor was stopped
