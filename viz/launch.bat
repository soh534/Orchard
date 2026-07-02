@echo off
REM Market Explorer launcher: starts the auto-syncing local server in its OWN
REM console window, which opens the browser. The server EXITS BY ITSELF shortly
REM after you close the browser tab (nothing left dangling); Ctrl-C in its window
REM also stops it cleanly (no "Terminate batch job" prompt - no batch is running
REM there). Double-click this (or pin a shortcut). Works from either machine.
cd /d "%~dp0.."
start "Orchard Market Explorer" ".venv\Scripts\python.exe" "viz\serve.py" --open
