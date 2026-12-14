# LocalRAG (MCP) – books → cleaned Markdown → RAG database → one encyclopedia per domain → Anki

**Easiest: double-click `Start_Panel.bat`** – a control panel in the browser (status, what to do next, a button for every step, job history).
Full guide: **[GUIDE.md](GUIDE.md)** (English, technical) · **[docs/USER_GUIDE_sr.md](docs/USER_GUIDE_sr.md)** (Serbian user guide: requirements, installation, workflow, moving to another PC).
New computer: `powershell -ExecutionPolicy Bypass -File .\install.ps1`

## What is in the folder

| File / folder | What it is | Copy to another PC? |
|---|---|---|
| `books_mcp_server.py` | Conversion PDF/EPUB/TXT → .md, OCR, cleanup, RAG, duplicates, fitness images | ✅ |
| `clean_md.py` | Text and code cleanup rules (must sit next to `books_mcp_server.py`) | ✅ |
| `knowledge_mcp_server.py` | Knowledge: one merged page per topic from all books + code tests | ✅ |
| `build_rag_db.py` | Builds the RAG database from scratch (resumable) | ✅ |
| `embedding_benchmark.py`, `rerank_qwen.py` | Embedding model benchmark, optional Qwen reranker | ✅ |
| `destileria.py` | Destileria: distils ALL knowledge of a domain (every chunk, no repetition, examples run in Docker, coverage) → pages + Anki |
| `learn.py` | Export of a domain (JSON / SQLite / one .md) + Anki flash cards |
| `MCP_Panel.py`, `Start_Panel.bat` | Control panel (GUI in the browser) | ✅ |
| `migrate_to_english.py` | One-time rename of the old Serbian names | ✅ |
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
| `_duplicates\`, `_reports\` | Removed duplicate copies; reports and panel history | optional |
| `panel_settings.json` | Panel settings | ✅ |

Not copied: Python, Tesseract, Node.js, Docker – `install.ps1` installs or checks them.

## Not in this repository

Books, converted Markdown, the RAG database, models and reports (`Input_Books/`, `Documents/`, `RAG_DB/`, `Models/`,
`_reports/` …) stay on the computer – see `.gitignore`. They are large and the books are copyrighted.
Clone this repository into the MCP folder (or copy the files there) and run `install.ps1`.

## Requirements

Windows, Python 3.12+, Tesseract OCR, Node.js (portable ZIP), Jan, optional Docker Desktop and Anki;
Python packages in `requirements.txt`. Qwen (OpenAI-compatible API) for code repair, the encyclopedia and cards.
