@echo off
REM Orchard SUPERVISOR launcher (2026-09-26): THE one process a trader machine starts at logon. Provisions the venv
REM (requirements.txt, Playwright's Chromium), then runs app\supervisor.py, which owns the code (fetch, gate, fast-forward),
REM the app server (serve.py --worker on 8770) and the trader (trader.py --loop), restarts them when they exit, keeps their
REM rolling logs under .local\logs, and answers on http://<machine>:8700/ with everything it knows.
REM The Startup shortcut (`python app\supervisor.py --install-service`) runs the supervisor WINDOWLESS (pythonw); this
REM file is the visible way to run it by hand; `python app\supervisor.py --stop` ends a running one.
REM CRLF + ASCII ONLY in this file (see launch.bat).
cd /d "%~dp0.."
".venv\Scripts\python.exe" "app\provision.py"
".venv\Scripts\python.exe" "app\supervisor.py"
