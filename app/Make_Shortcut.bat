@echo off
rem Creates the LocalRAG shortcut (project folder + Desktop). Run once.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0make_shortcut.ps1"
pause
