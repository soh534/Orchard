@echo off
REM Market Explorer launcher: start the auto-syncing local server, which opens
REM the browser. Each page load / refresh re-syncs data if there's a new session.
REM Double-click this (or pin a shortcut). The window stays open = server running;
REM close it to stop. Works from either machine.
cd /d "%~dp0.."
call ".venv\Scripts\python.exe" "viz\serve.py" --open
