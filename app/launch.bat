@echo off
REM Orchard's starter: double-click it, or let the Startup shortcut run it (supervisor.py --install-service). It makes .venv,
REM Orchard's own Python, of the version .python-version names, when .venv holds no Python that can install (the first time, or a window
REM closed while it was made: made again over it, nothing deleted), or says which Python to get. Then it runs the supervisor
REM (app\supervisor.py --run), which installs what lacks and starts and keeps the rest, each with its own log in .local\logs. THE
REM KEEPER: a loop - the supervisor exits 3 when code it loaded changed or a restart was asked: started again at once; 4 when it
REM stopped, saying why above it: the window waits; any other exit: again after ten seconds; a stop (Ctrl-C or --stop) leaves
REM .local\supervisor\stop and the loop ends. A RUNNING KEEPER READS ON FROM A BYTE OFFSET: the line after the
REM supervisor's starts at byte 1321, and the labels again and end stand in every version (the supervisor's rig holds both). CRLF +
REM ASCII ONLY (2026-08-30): bare-LF endings made cmd eat leading characters; .gitattributes pins it.
cd /d "%~dp0.."
call :whole
if errorlevel 1 goto make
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
:whole
".venv\Scripts\python.exe" -c "import sys, pip, importlib.metadata as m; sys.exit(not m.distribution('pip').read_text('RECORD'))" >nul 2>&1
goto :eof
:make
set /p PYV=<".python-version"
set MAKER=
py -%PYV% -c "" >nul 2>&1 && set MAKER=py -%PYV%
if not defined MAKER python -c "import sys; sys.exit(not sys.version.startswith('%PYV%.'))" >nul 2>&1 && set MAKER=python
if not defined MAKER goto nopython
echo Making Orchard's own Python %PYV% in the folder .venv (about 10 s) ...
%MAKER% -m venv .venv
call :whole
if not errorlevel 1 goto again
echo Orchard's own Python could not be made in the folder .venv.
goto halt
:nopython
echo Orchard runs on Python %PYV% (64-bit), and this computer has none: get it at https://www.python.org/downloads/ (the Windows
echo installer).
:halt
echo Orchard has stopped: the lines above say why. When that is mended, close this window and double-click launch.bat again.
pause >nul
goto :eof
:end
echo the supervisor was stopped
