# install.ps1 – prepares this computer for the MCP folder (books, RAG database, Knowledge)
# Run it once (from anywhere):
#   powershell -ExecutionPolicy Bypass -File .\app\install.ps1 [-LlmUrl http://host:port/v1/chat/completions] [-LlmModel name]
# Deletes nothing. Safe to run several times.

param(
    # Any OpenAI-compatible chat endpoint: Jan (default), llama.cpp server, vLLM, Ollama (/v1), LM Studio …
    [string]$LlmUrl = "http://127.0.0.1:1337/v1/chat/completions",
    [string]$LlmModel = ""          # empty = the scripts pick the server's model themselves
)
$ErrorActionPreference = "Continue"
$APP = $PSScriptRoot                                   # scripts: MCP\app\
$MCP = if ((Split-Path $APP -Leaf) -eq "app") { Split-Path $APP -Parent } else { $APP }   # data: MCP\
Set-Location $APP
function OK($t)    { Write-Host "  [OK]  $t" -ForegroundColor Green }
function WARN($t)  { Write-Host "  [!!]  $t" -ForegroundColor Yellow }
function TITLE($t) { Write-Host "`n== $t ==" -ForegroundColor Cyan }

TITLE "Python"
$py = $null
try { $py = (& py -3 -c "import sys; print(sys.executable)" 2>$null) } catch {}
if (-not $py) { try { $py = (& python -c "import sys; print(sys.executable)" 2>$null) } catch {} }
if ($py) {
    OK "Python: $py"
    & $py -m pip install --upgrade -r "$APP\requirements.txt"
    if ($LASTEXITCODE -eq 0) { OK "Python packages installed" } else { WARN "pip install failed – see the error above" }
} else {
    WARN "Python not found. Install Python 3.12+ from https://www.python.org/downloads/ (tick 'Add to PATH'), then run this script again."
}

TITLE "Folders"
OK $MCP
foreach ($d in "Input_Books", "Input_Done", "Documents", "RAG_DB", "Models", "Logs", "Reports") {
    if (Test-Path "$MCP\$d") { OK "$d exists" } else { New-Item -ItemType Directory "$MCP\$d" | Out-Null; WARN "$d did not exist – created empty" }
}

TITLE "Tesseract OCR"
$tess = "C:\Program Files\Tesseract-OCR\tesseract.exe"
if ($env:TESSERACT_CMD) { $tess = $env:TESSERACT_CMD }
if (Test-Path $tess) { OK "Tesseract: $tess" } else { WARN "Tesseract not found. Install it: https://github.com/UB-Mannheim/tesseract/wiki (default folder)." }

TITLE "Node.js (npx – for the RAG database)"
$npx = $null
$c = Get-Command npx.cmd -ErrorAction SilentlyContinue
if ($c) { $npx = $c.Source }
if (-not $npx) {
    foreach ($root in "$env:USERPROFILE\nodejs", "$MCP\nodejs") {
        $f = Get-ChildItem "$root\node-v*\npx.cmd" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($f) { $npx = $f.FullName; break }
    }
}
if ($npx) { OK "npx: $npx" } else { WARN "Node.js not found. Download the 'Standalone Binary (.zip)' from https://nodejs.org/en/download and unzip it to $env:USERPROFILE\nodejs\" }

TITLE "LLM server (OpenAI-compatible)"
if (-not $env:JAN_API_URL) {
    setx JAN_API_URL "$LlmUrl" | Out-Null
    $env:JAN_API_URL = $LlmUrl
    WARN "JAN_API_URL set permanently – open a NEW PowerShell window after this script"
} else { OK "JAN_API_URL = $env:JAN_API_URL" }
if (-not $env:JAN_MODEL -and $LlmModel) {
    setx JAN_MODEL "$LlmModel" | Out-Null
    $env:JAN_MODEL = $LlmModel
    WARN "JAN_MODEL set permanently"
} else { OK "JAN_MODEL = $(if ($env:JAN_MODEL) { $env:JAN_MODEL } else { "(automatic)" })" }
if ($env:ZNANJE_KOD_DOCKER -and -not $env:KNOWLEDGE_CODE_DOCKER) {
    setx KNOWLEDGE_CODE_DOCKER $env:ZNANJE_KOD_DOCKER | Out-Null
    WARN "KNOWLEDGE_CODE_DOCKER set from the old ZNANJE_KOD_DOCKER"
}

TITLE "Docker (optional – code tests in a container)"
$dk = Get-Command docker -ErrorAction SilentlyContinue
if ($dk) {
    & docker image inspect destileria-bash *> $null
    if ($LASTEXITCODE -ne 0) { WARN "Destileria bash image missing (optional): py app\destileria.py --build-image" }
    & docker image inspect knowledge-code *> $null
    if ($LASTEXITCODE -eq 0) { OK "Docker and the knowledge-code image exist" }
    else {
        & docker image inspect znanje-kod *> $null
        if ($LASTEXITCODE -eq 0) { & docker tag znanje-kod knowledge-code; OK "Old image znanje-kod tagged as knowledge-code" }
        else { WARN "Docker is installed, the image is not. Build it: docker build -t knowledge-code docker_code" }
    }
} else { WARN "Docker is not installed (optional)" }

TITLE "Script check"
if ($py) {
    & $py "$APP\books_mcp_server.py" --check
    & $py "$APP\knowledge_mcp_server.py" --check
}

TITLE "Shortcuts"
try {
    $ws = New-Object -ComObject WScript.Shell
    foreach ($old in @("$MCP\MCP LocalRAG.lnk", "$([Environment]::GetFolderPath('Desktop'))\MCP LocalRAG.lnk")) { if (Test-Path $old) { Remove-Item $old } }   # old name
    foreach ($lnk in @("$MCP\LocalRAG.lnk", "$([Environment]::GetFolderPath('Desktop'))\LocalRAG.lnk")) {
        $sc = $ws.CreateShortcut($lnk)
        $sc.TargetPath = "$APP\Start_Panel.bat"; $sc.WorkingDirectory = $APP
        $sc.IconLocation = "$APP\mcp.ico,0"; $sc.WindowStyle = 7
        $sc.Description = "LocalRAG control panel"; $sc.Save()
        OK "Shortcut: $lnk"
    }
} catch { WARN "Could not create shortcuts: $_" }

TITLE "Jan settings (Settings -> MCP Servers)"
Write-Host @"

  Books        (STDIO)
    Command:    $py
    Arguments:  $APP\books_mcp_server.py
    Env:        JAN_API_URL=$env:JAN_API_URL
                JAN_MODEL=$env:JAN_MODEL

  Knowledge    (STDIO)
    Command:    $py
    Arguments:  $APP\knowledge_mcp_server.py
    Env:        JAN_API_URL=$env:JAN_API_URL
                JAN_MODEL=$env:JAN_MODEL

  Local-Rag    (STDIO)
    Command:    npx
    Arguments:  -y   mcp-local-rag
    Env:        BASE_DIR=$MCP\Documents
                DB_PATH=$MCP\RAG_DB
                CACHE_DIR=$MCP\Models
                MODEL_NAME=Xenova/multilingual-e5-large
                RAG_DTYPE=q8

"@
Write-Host "Done. Details: GUIDE.md (chapter 'Moving to another computer')." -ForegroundColor Cyan
