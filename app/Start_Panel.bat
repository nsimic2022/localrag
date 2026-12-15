@echo off
rem MCP LocalRAG - starts the control panel (opens in its own window). This black window can stay minimised.
title MCP LocalRAG panel
cd /d "%~dp0"
where py >nul 2>nul && (py -3 MCP_Panel.py) || (python MCP_Panel.py)
if errorlevel 1 pause
