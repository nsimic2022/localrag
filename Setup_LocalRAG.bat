@echo off
rem LocalRAG - first start on a computer: downloads Python, Node.js, Tesseract and the packages into MCP\runtime.
rem Nothing is installed into Windows. Run it again any time to repair or complete the runtime.
title LocalRAG setup
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\setup_runtime.ps1"
pause
