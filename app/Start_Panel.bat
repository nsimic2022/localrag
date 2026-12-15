@echo off
rem LocalRAG - starts the control panel (it opens in its own window). This black window can stay minimised;
rem closing it stops the panel and the running job.
title LocalRAG panel
cd /d "%~dp0"
set "ERR=%~dp0..\Logs\panel_error.txt"
if not exist "%~dp0..\Logs" set "ERR=%~dp0panel_error.txt"
where py >nul 2>nul
if %errorlevel%==0 (py -3 MCP_Panel.py 2> "%ERR%") else (python MCP_Panel.py 2> "%ERR%")
if errorlevel 1 (
  powershell -NoProfile -Command "Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show('The LocalRAG panel did not start:' + [Environment]::NewLine + [Environment]::NewLine + ((Get-Content -LiteralPath $env:ERR -Tail 12) -join [Environment]::NewLine), 'LocalRAG') | Out-Null"
  type "%ERR%"
  pause
)
