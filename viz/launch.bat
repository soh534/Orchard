@echo off
REM Market Explorer launcher: starts the auto-syncing local server in its OWN
REM console window, which opens the browser. The server STAYS RUNNING (Edge
REM puts idle tabs to sleep, which used to trip the auto-exit watchdog overnight
REM so a morning refresh hit a dead server). Relaunching this replaces the old
REM server cleanly (_free_port); Ctrl-C in its window stops it manually.
cd /d "%~dp0.."
start "Orchard Market Explorer" ".venv\Scripts\python.exe" "viz\serve.py" --open
