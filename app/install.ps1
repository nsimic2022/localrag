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
    $pv = (& $py -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null)
    if ($pv -and [version]$pv -ge [version]"3.15") { WARN "Python ${pv}: works, but 3.12 or 3.13 is safer (onnxruntime has no 3.15 wheels yet)" }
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
try { & "$APP\make_shortcut.ps1" } catch { WARN "Could not create shortcuts: $_" }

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

  filesystem   (STDIO)
    Command:    npx
    Arguments:  -y   @modelcontextprotocol/server-filesystem   $MCP\Documents

  Local-Rag    (STDIO)
    Command:    npx
    Arguments:  -y   mcp-local-rag
    Env:        BASE_DIR=$MCP\Documents
                DB_PATH=$MCP\RAG_DB
                CACHE_DIR=$MCP\Models
                MODEL_NAME=Xenova/multilingual-e5-large
                RAG_DTYPE=q8

"@
if ($py) {
    TITLE "What can this computer run?"
    & $py "$APP\hardware.py"
}
if ($py -and (Test-Path "$MCP\MOVE_INFO.json")) {
    TITLE "Moved from another computer – checking"
    & $py "$APP\move_pc.py" --check
}
Write-Host "Done. Details: GUIDE.md (chapter 'Moving to another computer')." -ForegroundColor Cyan
