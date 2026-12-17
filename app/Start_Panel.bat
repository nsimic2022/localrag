@echo off
rem LocalRAG - starts the control panel (it opens in its own window). This black window can stay minimised;
rem closing it stops the panel and the running job.
title LocalRAG panel
cd /d "%~dp0"
set "ERR=%~dp0..\Logs\panel_error.txt"
if not exist "%~dp0..\Logs" set "ERR=%~dp0panel_error.txt"
rem the Python inside the folder (MCP\runtime, made by Setup_LocalRAG.bat) comes first
set "PY="
for /d %%d in ("%~dp0..\runtime\python\cpython-*") do if exist "%%d\python.exe" set "PY=%%d\python.exe"
if defined PY goto run
where py >nul 2>nul
if %errorlevel%==0 (set "PY=py") else (set "PY=python")
:run
"%PY%" MCP_Panel.py 2> "%ERR%"
if errorlevel 1 (
  powershell -NoProfile -Command "Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show('The LocalRAG panel did not start:' + [Environment]::NewLine + [Environment]::NewLine + ((Get-Content -LiteralPath $env:ERR -Tail 12) -join [Environment]::NewLine), 'LocalRAG') | Out-Null"
  type "%ERR%"
  pause
)
