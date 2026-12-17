# setup_runtime.ps1 - first start of LocalRAG on a computer: puts Python (and then everything else) into MCP\runtime.
# Nothing is installed into Windows. Started by Setup_LocalRAG.bat in the MCP folder.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$APP = $PSScriptRoot
$ROOT = Split-Path $APP -Parent
$RT = Join-Path $ROOT "runtime"
New-Item -ItemType Directory -Force -Path "$RT\uv", "$RT\_downloads" | Out-Null
Write-Host "LocalRAG setup - everything goes into $RT" -ForegroundColor Cyan

$py = Get-ChildItem "$RT\python" -Recurse -Filter python.exe -Depth 1 -ErrorAction SilentlyContinue | Sort-Object FullName | Select-Object -Last 1
if (-not $py) {
    if (-not (Test-Path "$RT\uv\uv.exe")) {
        Write-Host "1/3 uv (Python installer, 20 MB) ..."
        Invoke-WebRequest "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" -OutFile "$RT\_downloads\uv.zip"
        Expand-Archive "$RT\_downloads\uv.zip" -DestinationPath "$RT\_downloads\uv" -Force
        Copy-Item (Get-ChildItem "$RT\_downloads\uv" -Recurse -Filter uv.exe | Select-Object -First 1).FullName "$RT\uv\uv.exe"
    }
    Write-Host "2/3 Python 3.12 (30 MB) ..."
    $env:UV_CACHE_DIR = "$RT\uv\cache"
    & "$RT\uv\uv.exe" python install 3.12 --install-dir "$RT\python" --no-bin
    if ($LASTEXITCODE -ne 0) { throw "Python could not be installed" }
    $py = Get-ChildItem "$RT\python" -Recurse -Filter python.exe -Depth 1 | Sort-Object FullName | Select-Object -Last 1
}
Write-Host "Python: $($py.FullName)" -ForegroundColor Green
Write-Host "3/3 Python packages, Node.js, Node packages, Tesseract ..."
& $py.FullName "$APP\components.py" install packages node npm tesseract
& powershell -NoProfile -ExecutionPolicy Bypass -File "$APP\make_shortcut.ps1"
Write-Host ""
Write-Host "Done. Start LocalRAG with the LocalRAG shortcut; everything else is in the panel (Settings)." -ForegroundColor Cyan
