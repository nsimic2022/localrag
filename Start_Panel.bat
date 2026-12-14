@echo off
rem Double-click: starts the MCP Panel (opens in the browser). Keep the black window open while you work.
cd /d "%~dp0"
where py >nul 2>nul && (py -3 MCP_Panel.py) || (python MCP_Panel.py)
pause
