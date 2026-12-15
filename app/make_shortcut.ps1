# make_shortcut.ps1 – creates the "LocalRAG" shortcut in the project folder and on the Desktop.
# Double-click Make_Shortcut.bat (next to this file), or: powershell -ExecutionPolicy Bypass -File .\make_shortcut.ps1
$APP = $PSScriptRoot
$ROOT = if ((Split-Path $APP -Leaf) -eq "app") { Split-Path $APP -Parent } else { $APP }
$ws = New-Object -ComObject WScript.Shell
foreach ($old in @("$ROOT\MCP LocalRAG.lnk", "$([Environment]::GetFolderPath('Desktop'))\MCP LocalRAG.lnk")) {
    if (Test-Path $old) { Remove-Item $old }
}
foreach ($lnk in @("$ROOT\LocalRAG.lnk", "$([Environment]::GetFolderPath('Desktop'))\LocalRAG.lnk")) {
    $sc = $ws.CreateShortcut($lnk)
    $sc.TargetPath = "$APP\Start_Panel.bat"
    $sc.WorkingDirectory = $APP
    $sc.IconLocation = "$APP\mcp.ico,0"
    $sc.WindowStyle = 7                     # minimised: the panel opens in its own window
    $sc.Description = "LocalRAG control panel"
    $sc.Save()
    Write-Host "  [OK]  $lnk" -ForegroundColor Green
}
