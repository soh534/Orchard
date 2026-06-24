@echo off
REM Market Explorer launcher: refresh data if stale, then open the map.
REM Double-click this (or pin a shortcut to it). Works from either machine.
cd /d "%~dp0.."
call ".venv\Scripts\python.exe" "viz\refresh.py"
start "" "viz\index.html"
