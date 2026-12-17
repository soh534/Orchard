@echo off
REM Orchard TRADER launcher (2026-09-25): a machine becomes a trader by running this once. Provisions the venv
REM (requirements.txt, Playwright's Chromium), then runs the trader loop, which itself keeps IBKR's Client Portal
REM Gateway up and logged in (app\gateway.py: Java + the gateway installed if missing, the daily login done headless
REM from .local\ibkr\paper_login.json - fill that once with `python app\gateway.py --set-login`).
REM A MANUAL run only (2026-09-26): the trader machine starts app\launch.bat at logon, which owns the trader,
REM the app server and the code (app\supervisor.py --install-service writes that one Startup shortcut).
REM CRLF + ASCII ONLY in this file (see launch.bat).
cd /d "%~dp0.."
".venv\Scripts\python.exe" "app\provision.py" --install || (pause & exit /b 1)
".venv\Scripts\python.exe" "app\trader.py" --loop
