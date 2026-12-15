# MCP – books → cleaned Markdown → RAG database → one encyclopedia per domain

**Easiest: double-click the shortcut `MCP LocalRAG`** – the control panel opens in its own window (status, what to do next, a button for every step, job history). Scripts are in `app\`; in PowerShell `cd app` first.
Full guide: **[GUIDE.md](GUIDE.md)** (VS Code: Ctrl+Shift+V).
New computer: `powershell -ExecutionPolicy Bypass -File .\install.ps1`

## What is in the folder

| File / folder | What it is | Copy to another PC? |
|---|---|---|
| `books_mcp_server.py` | Conversion PDF/EPUB/TXT → .md, OCR, cleanup, RAG, duplicates, fitness images | ✅ |
| `clean_md.py` | Text and code cleanup rules (must sit next to `books_mcp_server.py`) | ✅ |
| `knowledge_mcp_server.py` | Knowledge: one merged page per topic from all books + code tests | ✅ |
| `build_rag_db.py` | Builds the RAG database from scratch (resumable) | ✅ |
| `embedding_benchmark.py`, `rerank_qwen.py` | Embedding model benchmark, optional Qwen reranker | ✅ |
| `learn.py` | Export of a domain (JSON / SQLite / one .md) + Anki flash cards |
| `MCP_Panel.py`, `Start_Panel.bat` | Control panel (GUI in the browser) | ✅ |
| `requirements.txt`, `install.ps1` | Python packages; new-computer setup + Jan settings | ✅ |
| `docker_code\` | Dockerfile for running code examples in a container (optional) | ✅ |
| `GUIDE.md`, `README.md` | Documentation | ✅ |
| `Input_Books\<domain>\` | New books go here | ✅ (empty) |
| `Input_Done\` | Originals that are already converted | optional |
| `Documents\<domain>\*.md` | Cleaned books (source for RAG) | ✅ |
| `Documents\_Knowledge\` | The encyclopedia | ✅ |
| `Documents\_original_md.zip` | Original .md before cleanup | ✅ |
| `RAG_DB\` | Vector database (LanceDB, multilingual-e5-large) | ✅ (or rebuild) |
| `Models\` | Embedding model cache | downloads itself |
| `Logs\`, `Reports\` | Panel job history and output; reports | optional |
| `panel_settings.json` | Panel settings | ✅ |

Not copied: Python, Tesseract, Node.js, Docker – `install.ps1` installs or checks them.
