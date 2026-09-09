@echo off
REM Orchard launcher: starts the auto-syncing local server in its OWN
REM console window, which opens the browser. The server STAYS RUNNING (Edge
REM puts idle tabs to sleep, which used to trip the auto-exit watchdog overnight
REM so a morning refresh hit a dead server). Relaunching this replaces the old
REM server cleanly (_free_port); Ctrl-C in its window stops it manually.
cd /d "%~dp0.."
REM THE PORT IS PINNED (2026-08-28): without it serve.py fell to the 8765 default while the
REM pane's launch config used 8770 -- TWO server trees ran side by side, neither replacing the
REM other (_free_port only clears its OWN port), double data pipelines on .local, and "the
REM server died" depended on which tree the browser happened to point at. One port, one tree.
REM CRLF + ASCII ONLY in this file (2026-08-30): bare-LF endings made cmd eat leading chars
REM CP932 console; .gitattributes now pins *.bat to CRLF so no editor can regress it.
REM PROVISION (2026-09-09): the venv follows requirements.txt and an NVIDIA card gets the CUDA torch (app\provision.py,
REM idempotent) - the same first-launch path that provisions the store: no machine-specific setup for the film or the net.
".venv\Scripts\python.exe" "app\provision.py"
start "Orchard" ".venv\Scripts\python.exe" "app\serve.py" 8770 --open
