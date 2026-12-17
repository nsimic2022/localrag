# LocalRAG – full guide

Books · Cleanup · RAG database · Knowledge · Learn · Destileria

Examples assume the project lives in `C:\LocalRAG` (any folder works; called **the project folder** below).
Updated: 14 December 2026 (cleanup rules: **v7**, embedding model: **multilingual-e5-large**)

---

## 0. Control panel (the easy way)

**Double-click the shortcut `LocalRAG`** in the project folder (or on the Desktop). No shortcut yet (new computer, or it does not open)? Double-click `app\Make_Shortcut.bat` once – Windows creates it. Without a shortcut: double-click `app\Start_Panel.bat`. If the panel cannot start, a message shows the error (also in `Logs\panel_error.txt`). The panel opens in its own window at `http://127.0.0.1:8765` (only this computer can reach it).
Keep the black window open while you work: closing it stops the panel and the running job.

- **System** (top): books waiting, cleaned Markdown, LLM server, Docker, free disk space, auto-add to RAG. Dots: 🟢 OK · 🟡 needs attention · 🔴 missing/error · ⚪ not applicable.
- **Knowledge base by domain**: one row per domain (books, encyclopedia, topics done, new books, code examples).
- **Next steps**: the panel tells you which step to run and why ("go →" scrolls to the button).
- **Steps 1–7**: every button shows *What / When / Why / Takes*. Risky actions ask for confirmation. Steps that need the LLM are marked **LLM**.
- **Live output** (right) with **■ Stop**. Finished work is kept and the next run continues.
- While a job runs, **stage tiles** (e.g. *Read & OCR → Filter & clean → Fix code → RAG: chunk + embed*) and a progress bar ("Book 12 of 58") sit above the output.
- **Job history**: every job with its full output (`Logs\`).
- **⚙ Settings**: Qwen address and model, Docker code tests on/off, auto-add to RAG, RAG database folder, embedding model (valid for jobs started from the panel).
- One job at a time, so two jobs never write to the RAG database at once.

Every command in this guide also works from PowerShell; the panel runs the same commands.

---

## Words used in this guide (always the same meaning)

| Word | Meaning |
|---|---|
| **Area** (domain) | One folder of books on one subject: `Input_Books\<area>\` → `Documents\<area>\`. Yours: add one in the panel (step 1 → *Add a knowledge area*). |
| **Book** | One PDF/EPUB/… → one cleaned Markdown file `Documents\<area>\<book>.md`. |
| **Part** (chunk) | A piece of a book of about one page (~3,500 characters), cut at headings. |
| **RAG database** | All parts of all books, with vectors for search by meaning. Used by Jan (and the encyclopedia) to find things. |
| **Item** | ONE piece of knowledge in the knowledge base: key (`ls -l`, `indicator: rsi`), question, short answer, example, sources, links. |
| **Knowledge base** | All items of one area, made by Destileria from all books – each piece of knowledge once. Shown as pages, index, map and mind map. |
| **Batch** | One Destileria run over the next book(s). Ends with a review; nothing goes on until you approve or undo it. |
| **Profile** | What counts as knowledge in a kind of area (kinds of items, questions, extra rules, card hints): `app\profiles\<name>.md`. |
| **Card** | One small Anki question → answer (or fill-in-the-blank) made from an item. One item → 0–4 cards. |

**The chain:** book → cleaned Markdown → parts → (a) RAG database for search in Jan; (b) Destileria, batch by batch,
with your review → knowledge base → cards → Anki. Rules: `destileria_rules.md` (distilling), `card_rules.md` (cards).

## 1. What is what

**Folder layout:**
```
LocalRAG\
  LocalRAG (shortcut)   ← start here: opens the panel in its own window
  README.md, GUIDE.md
  app\                      ← all scripts, rules, Docker files, icon, panel settings
  Input_Books\  Input_Done\  Documents\  RAG_DB\  Models\     ← your data
  Logs\                     ← panel job history + output of every job
  Reports\                  ← duplicates, rejected code, benchmarks
```
The black console window of the panel starts minimised; closing it stops the panel and the running job.
In PowerShell, run the scripts from the app folder: `cd C:\LocalRAG\app`.

```
Input_Books\<domain>\book.pdf|epub|txt
        │
        │  [1] books_mcp_server.py
        │      text + code   -> PyMuPDF / Tesseract OCR (code in PDFs is recognised by its font)
        │      exercise images -> Qwen vision (fitness only, when the server accepts images)
        │
        │  [2] clean_md.py – automatically right after conversion
        │      headers/index/contents removed, paragraphs, code into ```python blocks
        │      broken code -> Qwen (indentation + PEP8 only, strictly checked)
        ▼
Documents\<domain>\book.md        (+ book_images\ and fitness_assets.db for fitness)
        │
        │  [3] mcp-local-rag (Node.js/npx) – chunks + multilingual-e5-large embeddings
        ▼
RAG_DB\  (LanceDB)  ──►  Qwen in Jan searches the books (query_documents)
        │
        │  [4] knowledge_mcp_server.py – LLM server (OpenAI-compatible)
        │      topic map -> search per topic -> merge duplicates -> 1 page per topic -> code tested
        ▼
Documents\_Knowledge\<Domain>\NNN_topic.md   (+ 000_Index.md)  ──► automatically back into RAG
```

| Folder / file | Purpose |
|---|---|
| `Input_Books\` | Drop new material here, one subfolder per domain (`Python\`, `Linux\`, `AI\`, `fitness\`…): books (PDF, EPUB, TXT), saved web pages (HTML), scripts (`.py`, `.sh`) and notebooks (`.ipynb`). |
| `Input_Done\` | Original books that are already converted (moved from `Input_Books`, never deleted). |
| `Documents\` | Cleaned `.md` files (same subfolders). The RAG database is built from here. |
| `Documents\_original_md.zip` | **Original .md files before cleanup** – used to re-clean when the rules improve. |
| `Documents\_conversion.log` | Log of conversion, cleanup and RAG adds. |
| `Documents\fitness\fitness_assets.db` | Exercise images (stored inside as BLOB) + descriptions. |
| `Documents\_Knowledge\` | The encyclopedia: one page per topic + index (chapter 10). |
| `RAG_DB\` | The vector database. **Do not edit by hand.** |
| `Models\` | Embedding model cache. |
| `Reports\` | Reports: rejected code, duplicates, embedding benchmark. |
| `Logs\` | Panel job history and the full output of every job. |
| `_duplicates\` | Books removed as duplicates (moved, not deleted). |
| `MCP_Panel.py`, `Start_Panel.bat` | Control panel (chapter 0). |
| `books_mcp_server.py` | Conversion, cleanup, RAG, duplicates, fitness (MCP server for Jan + PowerShell). |
| `clean_md.py` | Cleanup rules. **Must sit next to `books_mcp_server.py`.** |
| `knowledge_mcp_server.py` | Knowledge – merges the books of a domain into an encyclopedia (chapter 10). |
| `build_rag_db.py` | Builds the RAG database from scratch, resumable (chapter 15). |
| `embedding_benchmark.py` | Compares embedding models on your books (chapter 14.2). |
| `rerank.py`, `reranker\` | Reranker for Local-Rag: local bge-reranker-v2-m3 or the LLM (chapter 14.1). `rerank_qwen.py` = old name, still works. |
| `learn.py` | Export of a domain to one file (JSON / SQLite / one .md) and Anki flash cards (chapter 17). |
| `install.ps1` | Prepares a new computer and prints the Jan settings (chapter 13). |
| `docker_code\` | Dockerfile for running code examples in a container (optional, 10.6). |
| `GUIDE.md`, `README.md` | This guide and a short overview. In VS Code: Ctrl+Shift+V. |

**Who runs Tesseract?** Nobody by hand – it lives in `C:\Program Files\Tesseract-OCR\`; the script calls it for scanned pages and code screenshots.
**Who runs the LLM?** Any OpenAI-compatible chat endpoint, set in `JAN_API_URL`: Jan's local server (`http://127.0.0.1:1337/v1/chat/completions`, the default), llama.cpp `llama-server`, vLLM, Ollama (`/v1`), LM Studio. Tested with **Qwen3.6-35B-A3B** on vLLM. Jan uses it for chat; the scripts call it directly for code repair, the encyclopedia, cards and image descriptions.
**Runs locally without any LLM:** conversion, OCR, text cleanup, PEP8 (black), embeddings and RAG search.

---

## 2. Installation (once)

Easiest: `powershell -ExecutionPolicy Bypass -File .\install.ps1` (chapter 13). By hand:

```powershell
cd C:\LocalRAG\app
py -m pip install -r requirements.txt                                   # includes black (PEP8)
setx JAN_API_URL "http://127.0.0.1:1337/v1/chat/completions"   # your LLM server
setx JAN_MODEL "qwen3.6-35b-a3b"                                 # optional; empty = automatic
```
After `setx` **close and reopen PowerShell**. Check: `$env:JAN_API_URL` must print the address.

- **Tesseract**: `C:\Program Files\Tesseract-OCR\tesseract.exe`. For Serbian books add `srp_latn.traineddata` from https://github.com/tesseract-ocr/tessdata_best to `tessdata\` (admin); the script then uses `eng+srp_latn`.
- **Node.js** (for RAG): `winget install OpenJS.NodeJS.LTS`, or without admin rights: https://nodejs.org/en/download → **Standalone Binary (.zip)** → unzip to `%USERPROFILE%\nodejs\` so that `…\node-v…-win-x64\npx.cmd` exists. (Elsewhere: env `RAG_NPX` = full path to `npx.cmd`.)
- **Check:**
  ```powershell
  py books_mcp_server.py --check          # everything ✅
  py knowledge_mcp_server.py --check      # RAG search ✅ and LLM ✅
  ```

---

## 3. Main workflow

### 3.1 New books (every time)
Drop them into `Input_Books\<domain>\`, LLM server running, then (panel step 1, or):
(Also accepted: `.html`/`.htm` – menus, ads and scripts are removed, code blocks kept; `.py`/`.sh` – become a "code source":
the leading docstring/comment as text, the list of functions, and the code in one block; `.ipynb` – markdown cells as text,
code cells as code. Subfolders are kept, so a whole project folder can be dropped in. `main.py` becomes `main_py.md`.)
```powershell
py books_mcp_server.py --convert-all                    # convert → clean → add to RAG (automatic)
py books_mcp_server.py --move-done                      # originals → Input_Done
py books_mcp_server.py --duplicates                     # is the same book already there? all domains at once (11.4)
py knowledge_mcp_server.py --update Python              # encyclopedia: new topics + refreshed pages, one step
```
`--update` = `--new-topics Python --apply` followed by `--all Python`. Step by step instead:
```powershell
py knowledge_mcp_server.py --new-topics Python           # report only: 🆕 missing topics, 🔄 pages worth refreshing
py knowledge_mcp_server.py --new-topics Python --apply   # add them to the map + mark pages for refresh
py knowledge_mcp_server.py --all Python                  # writes only new and marked topics
```
Qwen proposes the new topics by comparing the chapters of books added after the map was made with the existing topics. You can edit the map by hand (`_topic_map.json`) at any time.

### 3.2 How far is it? (progress)
```powershell
cd C:\LocalRAG\app
$all = Get-ChildItem .\Documents -Recurse -Filter *.md | Where-Object FullName -notmatch '_Knowledge'
$ok  = $all | Where-Object { (Get-Content $_.FullName -TotalCount 5) -match 'cleaned: v7' }
"Cleaned: $($ok.Count) / $($all.Count)"
Get-Content .\Documents\_conversion.log -Tail 3          # is it still running?
```
If the time of the last line does not change for ~15 min and the window is back at `PS C:\...>`, the job stopped – run it again, it continues.

### 3.3 Is everything in RAG?
```powershell
py books_mcp_server.py --rag-missing                     # should be 0
py books_mcp_server.py --rag-ingest-missing              # adds what is missing, deletes nothing
```

**While a long job runs:** don't search RAG in Jan (both write to the same database), set Sleep = **Never** on the charger, keep the window open and check progress in a **second** window.

---

## 4. books_mcp_server.py from PowerShell

**Always `cd` into the app folder first** – `cd C:\LocalRAG\app` (otherwise: `can't open file ...`).

### 4.1 Conversion
| Command | What it does |
|---|---|
| `py books_mcp_server.py --pending` | Books in `Input_Books` without a Markdown file yet |
| `py books_mcp_server.py --dry-run` | Same + where each ends up and whether it is "text" or "fitness" |
| `py books_mcp_server.py --convert-all [--force]` | Converts what is missing (or everything). **Ctrl+C** = stop; next run continues |
| `py books_mcp_server.py --convert-single "part of name" [--force]` | One book |
| `py books_mcp_server.py --move-done` | Converted + cleaned originals → `Input_Done` |

Stops by itself when free disk space drops below `MIN_FREE_GB` (8 GB) and prints "⚠ RAG NOT added".

**Figures:** diagrams, charts and screenshots that are not code are saved to `<book>_images\` with their caption
("Figure 3.1: …") and linked in the `.md`. Code screenshots are OCR'd into text as before. Settings: `FIGURES=0` (off),
`FIGURE_MIN_PX` (220), `FIGURE_MAX_PER_BOOK` (400).
Books converted before 14 Dec 2026 have no figures: `py books_mcp_server.py --add-figures [--domain Python]` (panel step 3
**Add figures to older books**) takes them from the original PDF in `Input_Done` and links them under the right page –
the text is not touched. Run it **before** building the RAG database. EPUB books have no page markers and are skipped.

### 4.2 Cleanup of existing .md
| Command | What it does |
|---|---|
| `py books_mcp_server.py --clean-file "Documents\Python\book.md" [--force] [--no-llm] [--no-rag]` | One file (+ re-add to RAG) |
| `py books_mcp_server.py --clean-existing [--domain Python] [--limit N] [--no-llm] [--force]` | All files not cleaned with the latest rules |
| `py books_mcp_server.py --rejected-report` | Code Qwen could not fix (11.5) |

`Qwen: code 110/110` while running = Qwen works. `(no model – will be done later)` = LLM server unreachable or `JAN_API_URL` not set; the file is marked `no-llm` and fixed on the next `--clean-existing`.

### 4.3 Duplicates
| Command | What it does |
|---|---|
| `py books_mcp_server.py --duplicates [--domain Python]` | Report + plan (moves nothing); without `--domain` all books at once, also across domains |
| `py books_mcp_server.py --duplicates-apply` | Moves **approved** plan entries to `_duplicates\` and removes them from RAG |
Review in the panel (step 2, side by side) – see 11.4.

### 4.4 Images and fitness
| Command | What it does |
|---|---|
| `--vision-test` | Can the server read images (model list → text → image) |
| `--describe-pending` | Sends images without a description to Qwen |
| `--db-test` | Fitness database test |
| `--exercises` | The same exercises across books |
| `--export-image 12` | Extracts image 12 to a file |

---

## 5. Jan – MCP servers

After every script or setting change: **toggle the server off and on**.

### 5.1 Books (`books_mcp_server.py`)
| Field | Value |
|---|---|
| Transport | `STDIO` |
| Command | `C:\Users\<you>\AppData\Local\Programs\Python\Python3xx\python.exe` |
| Arguments | `C:\LocalRAG\app\books_mcp_server.py` |
| Env | `JAN_API_URL=http://127.0.0.1:1337/v1/chat/completions`, `JAN_MODEL=qwen3.6-35b-a3b` |

Remove the old `INPUT_DIR` / `OUTPUT_DIR` env values (they pointed to the Serbian folders); without them the script uses `Input_Books` / `Documents`.

| You write to Qwen | Tool |
|---|---|
| "check the OCR environment" | `check_ocr_environment` |
| "which books are waiting?" | `list_pending_books` |
| "convert all books" / "convert the asyncio book" | `convert_all_books` / `convert_single_book` |
| "conversion status" / "stop the conversion" | `conversion_status` / `stop_conversion` |
| "clean the existing md files for Python" | `clean_existing_md` |
| "rejected code report" | `rejected_code_report` |
| "add everything missing to RAG" | `rag_sync_missing` |
| "describe exercise images without a description" | `describe_pending_images` |
| "test the fitness database" / "find leg exercises" / "which exercises repeat?" | `test_fitness_db` / `get_fitness_exercises` / `find_same_exercises` |

For big batches, PowerShell or the panel is better (progress, easy stop).

### 5.2 Knowledge (`knowledge_mcp_server.py`)
Same Command and Env as above, Arguments `C:\LocalRAG\app\knowledge_mcp_server.py`.
Tools: `check_knowledge_environment`, `make_topic_map`, `show_topic_map`, `write_topic`, `write_all_topics`, `knowledge_status`, `stop_knowledge_job`, `read_topic`, `probe_search`.

### 5.3 Local-Rag (`npx -y mcp-local-rag`)
```
BASE_DIR   = C:\LocalRAG\Documents
DB_PATH    = C:\LocalRAG\RAG_DB
CACHE_DIR  = C:\LocalRAG\Models
MODEL_NAME = Xenova/multilingual-e5-large
RAG_DTYPE  = q8
```
**The model must be the same for adding and searching.** Until the new database is built, keep Local-Rag switched off in Jan (or it creates an empty database with whatever model it has).

---

## 6. Local-Rag details

Search across all books. It does not convert anything – it only reads `.md` from `Documents` and keeps them in `RAG_DB`. A ```` ``` ```` code block always stays in one chunk.

| You write to Qwen | Tool |
|---|---|
| "find in the books how asyncio gather works" | `query_documents` |
| "read the text around that passage" | `read_chunk_neighbors` |
| "which books are in RAG?" / "RAG status" | `list_files` / `status` |
| "add file X to RAG" / "remove book X from RAG" | `ingest_file` / `delete_file` |

⚠️ **Never use `sync` / `sync_start`.** It adds new files but **deletes from the database every book that is no longer in `Documents`**. The scripts use `ingest` (replaces only that book).

From PowerShell:
```powershell
$env:MODEL_NAME="Xenova/multilingual-e5-large"; $env:RAG_DTYPE="q8"
$RAG = @("-y","mcp-local-rag","--db-path","C:\LocalRAG\RAG_DB","--cache-dir","C:\LocalRAG\Models")
$NPX = (Get-ChildItem %USERPROFILE%\nodejs\node-v*\npx.cmd | Select-Object -First 1).FullName
& $NPX @RAG status
& $NPX @RAG query "asyncio gather timeout"
```

---

## 7. VS Code

**File → Open Folder** → the project folder. Terminal **Ctrl+`** – all commands work the same. Preview `.md` with **Ctrl+Shift+V**; hidden markers (`<!-- … -->`) are visible only in the source.

---

## 8. Everyday use

- **Programming books:** drop into `Input_Books\Python\` (or `Linux\`, `AI\`, a new folder) → panel step 1 **Convert new books** → step 2 duplicates now and then → step 5 **Update encyclopedia**.
- **Fitness / sport books:** `Input_Books\fitness\` (also `sport\`, `trening\`, `yoga\`…). The category comes from the **folder**, not the name. Images → `Documents\fitness\<book>_images\` + `fitness_assets.db`. If your LLM server does not accept images, images wait as "pending"; once it does: `--vision-test`, then `--describe-pending`.

---

## 9. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `can't open file ...` | Not in the app folder | `cd C:\LocalRAG\app` |
| `(no model – will be done later)` | LLM server unreachable or `JAN_API_URL` not set | Chapter 2; the file gets `no-llm` and is fixed by the next `--clean-existing` |
| Server shown as `127.0.0.1:1337` | `JAN_API_URL` not set in that window | Chapter 2 |
| Stuck on one book with no output for minutes | Bug in the cleanup rules | **Ctrl+C** (nothing breaks), tell Claude the book name |
| `Retryable commit conflict` | Someone else writes to RAG (Local-Rag in Jan) | Retried 3×; otherwise `--rag-ingest-missing` later |
| Server red in Jan | Script or packages changed | Toggle off/on; `--check` |
| `npx not found` | No Node.js | Chapter 2 |
| `pep8 0` everywhere | black missing | `py -m pip install black` |
| `--vision-test`: "At most 0 image(s)…" | Images disabled on the server | Admin: vLLM `--limit-mm-per-prompt '{"image": 4}'` |
| `URLError` / timeout to the LLM | Server down / wrong URL | Start the server, check `JAN_API_URL` |
| `EPUB is damaged` | Broken file | Download the book again |
| Scanned PDF takes long but `page X/Y` changes | OCR page by page | Wait |
| "Vertical" text, one word per line | Old PDF extraction | Fixed (11.1); `--clean-file "…" --force` |
| Disk almost full / os error 112 | Original ZIP + RAG grow | Free space; jobs stop by themselves below 8 GB |
| RAG refuses: model mismatch | `RAG_DB\_model.json` records another model | Use the same `RAG_MODEL_NAME` as the database |

---

## 10. Knowledge – one encyclopedia from hundreds of books

For one domain (e.g. `Python`) it writes one page per topic. The same content from different books is merged (it remembers which books agree), every claim carries a source `[K3]`, and the page ends with a list of books. Pages are in **English** (`KNOWLEDGE_LANGUAGE` changes that). Books and `RAG_DB` are only read. Finished pages go into RAG automatically.

### 10.1 Order (panel step 5, or PowerShell)
```powershell
py knowledge_mcp_server.py --check
py knowledge_mcp_server.py --map Python --topics 120     # 1) topic map (Qwen completes it to ~120)
#    -> review Documents\_Knowledge\Python\_topic_map.json (add/remove topics and queries)
py knowledge_mcp_server.py --probe Python "asyncio gather"   # search only, no Qwen
py knowledge_mcp_server.py --topic Python asyncio        # 2) TRY one topic -> read the page
py knowledge_mcp_server.py --all Python --limit 10       # 3) first 10 topics
py knowledge_mcp_server.py --all Python                  # 4) the rest (Ctrl+C = stop, continues)
py knowledge_mcp_server.py --status Python
```
| Command | What it does |
|---|---|
| `--topic Python asyncio --force` | Rewrite one topic |
| `--map Python --force` | New map (existing pages stay) |
| `--all Python --force` | Rewrite all topics |
| `--update Python` | After adding books: new topics + refreshed pages, written (3.1) |
| `--new-topics Python [--apply]` | The same in two steps |
| `--test-code Python [topic]` | Re-run the code examples |

**Newer wins, outdated is removed:** every book gets its year and edition (from the first pages and the file name),
shown next to the source, e.g. `[K3] Fluent Python (2022, 2. ed.)`. When the same text is in two books, the newer book's
copy is kept. Qwen is told that the newest source and the current version of the language/tool win: deprecated
approaches (Python 2, removed functions, old APIs) are never shown as the recommended way – only in the section
**Outdated approaches**, with what to use instead. Examples that do not run after 2 fix attempts are marked on the page.

**Figures on pages:** figures found in the passages are offered to Qwen as `[FIG1: caption]`; it places at most 3 that
really help. The page links the image in the book's `_images` folder (not copied).

### 10.2 Where the result is
- `Documents\_Knowledge\Python\000_Index.md` – contents with links
- `001_topic.md` … – pages
- `_topic_map.json` – the map (editable), `_state.json` – what is done, `_knowledge.log` – log

### 10.3 Code check (automatic for every page)
Every ```` ```python ```` example in the *Code examples* section is actually run (temp folder, `python -I`, 15 s; 30 s in Docker).
If it fails or uses an undefined name, Qwen fixes it minimally (imports, definitions, a demo) – accepted only if it then runs.
Each example gets a hidden marker `<!-- code: ok – ran -->` / `ok – ran after fix` / `not run (...)` / `ERROR: ...`, and the page header gets `code_check: 3/3 run, 1 fixed`.
Code that needs the network, writes files, opens a GUI, waits for `input()` or needs a missing package is marked "not run".

### 10.4 Settings (env, optional)
| Variable | Default | Meaning |
|---|---|---|
| `KNOWLEDGE_LANGUAGE` | `English` | e.g. `Serbian (Latin script)` |
| `KNOWLEDGE_MAX_SOURCE_CHARS` | `60000` | Source characters per topic |
| `KNOWLEDGE_MAX_PASSAGES` | `40` | Max passages per topic |
| `KNOWLEDGE_MAX_PER_BOOK` | `3` | Max passages from one book per topic |
| `KNOWLEDGE_MAX_TOKENS` | `8000` | Page length |
| `KNOWLEDGE_AUTO_RAG` | `1` | `0` = don't add pages to RAG |
| `KNOWLEDGE_CODE_TEST` | `1` | `0` = don't run code examples |
| `KNOWLEDGE_CODE_TIMEOUT` | `15` (`30` in Docker) | Seconds per example |
| `KNOWLEDGE_CODE_DOCKER` | `0` | `1` = run examples in Docker |
| `KNOWLEDGE_CODE_DOCKER_IMAGE` | `knowledge-code` | Docker image |
The old `ZNANJE_*` names still work.

### 10.5 Problems
| Symptom | Fix |
|---|---|
| `Qwen: ❌ … (LLM server reachable?)` | Start the LLM server; after 3 errors in a row `--all` stops – run again |
| `No topic map` | First `--map Python` |
| Topic uses few books | Add better queries (English, function names) to `_topic_map.json`, then `--topic … --force` |
| Page has an error | Check the `[K#]` source in the book; `--topic … --force` |

### 10.6 Docker for code tests (optional, safer)
```powershell
docker build -t knowledge-code docker_code        # once (or: docker tag znanje-kod knowledge-code)
setx KNOWLEDGE_CODE_DOCKER 1                       # or panel ⚙ Settings
py knowledge_mcp_server.py --docker-test
```
Runs with no network, read-only, `/tmp` in RAM, 1 GB / 1 CPU.

---

### Text quality check
Panel step 3 → **Check text quality (all books)** (or `py text_check.py [domain]`, `py text_check.py --book <file>`).
Read-only. Lists, per book and in total, what is wrong in the text, with examples, and gives each book a score
(problems per 10,000 words: 🟢 ≤ 2, 🟡 ≤ 10, 🔴 > 10). Report: `Reports\text_quality.md`.

| Problem | Example | What happens |
|---|---|---|
| broken_hyphen | `per‐ sonal`, `confer- ence` | joined by the cleanup (a real compound such as `built-in` keeps its hyphen) |
| typo_hyphen | `command‐line` (U+2010/U+2011) | becomes `command-line`, so search finds it |
| mojibake | `donâ€™t` | repaired with ftfy |
| letter_spaced | `S U M M A R Y` | joined when it is a word of the book |
| dot_leaders | `Preface����` | becomes `Preface …` |
| private_use | `` (Symbol font) | Greek letters and math signs mapped back (`α ∑ ≤ ∞ ∂`), other icons removed |
| replacement | `Reserve�s` | a letter is lost in the PDF – only a new conversion with OCR helps |
| repeated_line, long_paragraph, garbage | page headers left, merged paragraphs, bad OCR | report only |
| no_space, glued_words | `end.Next`, `thequickbrownfox` | info only (often code names) |

**Clean up existing Markdown** applies the fixable ones also to books cleaned earlier – quickly, without the LLM –
and removes those books from `RAG_DB\_progress.json`, so the next *Build the RAG database* re-adds them.

## 11. Markdown cleanup – what exactly happens

Automatic for every new book; for existing ones `--clean-existing`. The original of every file is saved in `Documents\_original_md.zip` before the first change.

### 11.1 Text
- Removed: page numbers, repeated headers/footers, watermarks, cover, copyright/ISBN, ads, "page intentionally left blank", the **index** at the end and the **table of contents**.
- OCR garbage is removed only when a page is full of garbled words; a page with code is **never** removed.
- Hyphenated words and broken sentences are joined; `•` becomes a list; "Chapter 6…" and "2.3. Title" become headings.
- **Books broken into one word per line** (old PDF export): words are joined back into sentences. Only when ≥30% of the book's lines look like that – other books are unchanged.
- Small things: line endings, ligatures, invisible control characters, tabs.

### 11.2 Code – without the model
Code is put into ```` ```python ```` / ```` ```bash ```` / ```` ```text ```` blocks (in newer PDFs by **font**, with exact indentation). Numbered listings lose their numbers; docstrings stay in the block; code split across pages is joined; strings broken by page width are joined; Jupyter `In [3]:` and output are separated; REPL `>>>` sessions with code only become plain code; `↩` continuation arrows, Markdown escapes and typographic quotes are fixed; valid code is formatted with `black`.

### 11.3 Code – with Qwen (broken code only, strictly checked)
Code Python cannot parse goes to Qwen (`CLEAN_PARALLEL=6` in parallel): 1st try returns reformatted code; 2nd try returns only indentation numbers, which cannot change a character. Accepted only if the result is valid Python and Qwen changed only whitespace, moved non-code lines (program output) to a text block, or restored up to 3 characters OCR lost (marked `<!-- code-fixed (OCR): … -->`). Everything else stays original with `<!-- code-not-fixed: reason -->` and goes to the report (11.5).

### 11.4 Duplicate books
Same books under another name and older editions clutter search and falsely boost "confirmed in N books". Detected by **content**.
- In the plan: nearly identical content (≥70%), **or** similar content **and** the same title. Similar content with a different title → "check manually" list.
- Kept: Python 3 code → no MEAP/"(1)" → newer year/edition → less OCR → bigger book.
- Panel step 2 → **Review duplicates side by side**: both books next to each other (size, year, edition, headings, beginning and middle); per pair **Approve / Keep the red one instead / Not a duplicate**; **Save decisions** → **Apply approved duplicates**. Only approved pairs are moved.
- Nothing is deleted. To restore: move the file back to `Documents` and run `--rag-ingest-missing`.

### 11.5 Rejected code
Every unfixed block goes to `Reports\rejected_code.jsonl`; `--rejected-report` writes `Reports\rejected_code_report.md`. Loop: run a small batch, tell Claude, Claude improves `clean_md.py` (new rules version), files cleaned with an older version are redone from the originals.

### 11.6 Rules versions
Every cleaned file has a hidden marker at the top, e.g. `<!-- cleaned: v7 -->` (or `v7 no-llm`). Old files with `<!-- sredjeno: v7 -->` count as the same.
v1 code blocks, headers, paragraphs, PEP8 · v2 index/contents/cover out · v3 REPL, apostrophes · v4 docstrings, escapes, RAG retries · v5 dotted contents, numbered listings · v6 broken strings, Jupyter, `↩` · v7 Qwen may split off non-code lines and restore a lost character.

### 11.7 Time
Cleanup: seconds per book; Qwen: many short calls (parallel); RAG add: the longest part. About 1.5 min per book.

---

## 12. Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `INPUT_DIR` / `OUTPUT_DIR` | `<project>\Input_Books` / `<project>\Documents` | Input books / output `.md` |
| `TESSERACT_CMD` | `C:\Program Files\Tesseract-OCR\tesseract.exe` | Tesseract |
| `OCR_LANG` | `auto` | e.g. `eng+srp_latn` |
| `OCR_SCREENSHOTS` | `1` | OCR code screenshots in text books |
| `VISION` | `auto` | `off` = never call the vision model |
| `JAN_API_URL` | `http://127.0.0.1:1337/...` | Any OpenAI-compatible endpoint |
| `JAN_MODEL` | (auto) | e.g. `qwen3.6-35b-a3b` |
| `FITNESS_FOLDERS` | `fitness,sport,…` | Subfolders whose images are kept |
| `CLEAN` / `CLEAN_LLM` / `CLEAN_PARALLEL` / `CLEAN_MARKERS` | `1` / `auto` / `6` / `1` | Cleanup on, Qwen use, parallel calls, hidden markers (old `SREDI_*` still work) |
| `MIN_FREE_GB` | `8` | Stop when the disk is this full |
| `RAG_AUTO_INGEST` | `1` | `0` = don't add to RAG automatically |
| `RAG_DB_PATH` | `<project>\RAG_DB` | Database folder |
| `RAG_CACHE_DIR` | `<project>\Models` | Model cache |
| `RAG_MODEL_NAME` | `Xenova/multilingual-e5-large` | Embedding model (same as Local-Rag in Jan) |
| `RAG_DTYPE` | `q8` | Model precision |
| `RAG_NPX` | (searched) | Full path to `npx.cmd` |
Knowledge: see 10.4.

---

## 13. Moving to another computer

Nothing is converted, cleaned, embedded or distilled again – the whole folder moves as it is.

**Old computer**
1. Panel step 8 → **Prepare for moving to another computer** (or `py app\move_pc.py --prepare`).
   Writes `MOVE_INFO.json` and `Reports\move_prepare.md` with the size and the exact copy command.
2. Close Jan, then copy to the USB stick (exFAT or NTFS, big enough – see the report):
   ```powershell
   robocopy "C:\Users\<you>\Downloads\MCP" "E:\MCP" /E /R:1 /W:1 /XD __pycache__ window_profile
   ```

**New computer – tools (once)**

| Tool | Version | Why |
|---|---|---|
| Python | **3.12 or 3.13** (tick *Add to PATH*); 3.15 works but has no onnxruntime yet | all scripts |
| Node.js | LTS | RAG database (mcp-local-rag), local reranker |
| Tesseract OCR | 5.x, default folder | scanned books |
| Jan | latest | chat with the books |
| NVIDIA driver | latest | only for a local LLM |
| Docker Desktop | optional | safe code tests |

**New computer – copy and start**
1. Copy `E:\MCP` to the **same path** as before if you can (you can create that folder even with another user name).
   Any other place works too.
2. `powershell -ExecutionPolicy Bypass -File <folder>\app\install.ps1` – installs the packages, makes the shortcut,
   prints the Jan settings for THIS computer and, because `MOVE_INFO.json` is there, runs the check.
3. Panel step 8 → **Check this computer after moving** (`move_pc.py --check`): every tool, every folder compared with
   the old computer (incomplete copy is reported), the search model, and whether the RAG database points into this folder.
   Report: `Reports\move_check.md`.
4. Only if the check says so (the folder is at a different path): **Fix paths after moving** (`move_pc.py --fix-paths`,
   `--dry-run` first if you like). It rewrites only the book paths in the RAG database and in the Destileria /
   Knowledge state files – seconds, no rebuilding. **Undo path fix** (`--undo-paths`) puts everything back.
5. Jan: its MCP settings live in `%APPDATA%\Jan\data\mcp_config.json`, **outside** the MCP folder. *Prepare for moving*
   saved a copy without keys in `MCP\Backup\jan\`. On the new computer: start Jan once, close it, then panel step 8 →
   **Make Jan MCP settings for this computer** (`move_pc.py --jan-config`, writes `Reports\jan_mcp_config.json`, Jan untouched)
   → **Write the Jan MCP settings** (`--jan-write`; Jan must be closed, the old file stays next to it as
   `mcp_config.before_localrag_<date>.json`). All your servers come back; books, knowledge, local-rag and filesystem get
   this computer's Python, Node.js and folders, your search settings (keyword weight, reranker) are kept.
   Keys are never copied: servers that need one (e.g. Serper) come back switched off – enter the key in Jan and switch them on.
   LLM key: `setx JAN_API_KEY …`, then restart Jan (never in a file).

**Who does what on a computer with a strong graphics card (e.g. NVIDIA 16 GB)**

| Work | Runs on | Setting |
|---|---|---|
| Thinking: code repair, Destileria, cards, encyclopedia, answers in Jan | the big Qwen on the LLM server (data centre) | `JAN_API_URL`, `JAN_MODEL`, `JAN_API_KEY` |
| Embedding (books → RAG database, every search) | the graphics card, through DirectML | ⚙ Settings → *Embedding runs on* → GPU, after panel step 4 → *Speed test on the GPU* |
| Local reranker | CPU (fast enough, ~1–3 s per search) | – |
| OCR of scanned books | CPU – Tesseract has no GPU version | – (a GPU OCR such as Marker/Docling is a later option) |
| Converting, cleaning, chunking | CPU – simple text work, a GPU would not speed it up | – |

The RAG database stays in its precision (q8). The GPU test therefore measures q8 on the graphics card first – if it is
faster, new books go to the GPU right away, nothing is rebuilt. It also measures fp16, which only pays off for a
completely new database.

Why the fix is needed: the RAG database stores the full path of every book. With a different folder the search
still works, but `Build the RAG database` would see every book as new.

---

## 14. Search quality

### 14.1 Reranker (recommended)
The embedding model finds 20–30 candidates; the reranker reads each one together with the question and puts the
really relevant ones first. `app\rerank.py` has two engines:

| Engine | What | Speed | Needs |
|---|---|---|---|
| **local** | `bge-reranker-v2-m3` (multilingual cross-encoder, int8, ~0.6 GB in `Models\`) on the CPU | a few seconds per search (**Test the reranker** shows yours) | one download; Node.js (already there) or Python `onnxruntime` |
| **llm** | the LLM server scores the passages | several seconds, depends on the server | the LLM server |

`RERANK_ENGINE=auto` (default) uses *local* if it is downloaded, otherwise *llm*; if both fail, the original order is
kept – search never breaks.

1. Panel step 8 → **Download the local reranker** (or `py rerank.py --download`), then **Test the reranker**.
   On Python 3.15 there is no `onnxruntime` yet; the model then runs in Node.js with the transformers.js that
   mcp-local-rag already installed (`app\reranker\rerank.mjs`). If it is not found: `npm install --prefix app\reranker`.
2. Jan → Local-Rag → Env:
```
RAG_RERANK_CMD=C:\Users\<you>\AppData\Local\Programs\Python\Python3xx\python.exe C:\LocalRAG\app\rerank.py --query {query} --top {top}
RAG_RERANK_TIMEOUT_MS=30000
RAG_HYBRID_WEIGHT=0.6
JAN_API_URL=http://127.0.0.1:1337/v1/chat/completions
```
   (The old `rerank_qwen.py` still works – it now calls `rerank.py`.)
3. **Keyword weight** `RAG_HYBRID_WEIGHT` (mcp-local-rag): 0 = meaning only, higher = exact words (command names,
   functions, error codes) count more. Default 0.6. Panel step 8 → **Tune search** measures 0.6 / 0.8 / 1.0 with and
   without the rerankers on your books; put the best values into Jan.

In Jan's assistant instructions add: *"When searching the books, ALWAYS write the query in English, short, with technical terms."*

| Env (`rerank.py`) | Default | Meaning |
|---|---|---|
| `RERANK_ENGINE` | `auto` | `auto` / `local` / `llm` / `off` |
| `RERANK_MAX_TOKENS` | `384` | Question + passage length the model reads |
| `RERANK_MODEL` | `onnx-community/bge-reranker-v2-m3-ONNX` | Any ONNX cross-encoder with `tokenizer.json` |
| `RERANK_NODE_TIMEOUT_S` | `25` | Time limit of the Node.js path |

### 14.2 Embedding benchmark
Panel step 8 → **Compare embedding models (optional)** (or `py embedding_benchmark.py`). Builds small test databases in `Reports\embedding_test` from 25 books with *all-MiniLM-L6*, *multilingual-e5-large* and *bge-m3*; Qwen writes 120 questions (English + Serbian); measures hit@5, MRR and speed. Report: `Reports\embedding_benchmark.md`.
Only the search settings: `py embedding_benchmark.py --models e5-large --rerankers local,llm --weights 0.6,0.8,1.0` (= panel **Tune search**).

---

## 15. Building the RAG database (multilingual-e5-large)

Since 14 Dec 2026 the database is built **from scratch** with *multilingual-e5-large* (100 languages incl. Serbian; q8 = faster on CPU). The old database was deleted.

1. Panel step 4 → **New database: speed test** (`py build_rag_db.py --test`, 10–30 min; first run downloads the model) → speed, estimated time and size.
2. Convert the remaining books with ⚙ Settings → auto-add to RAG **off**, review duplicates per domain.
   Then panel step 3 → **Add figures to older books** (once, all domains).
3. Panel step 4 → **Build the RAG database** (`py build_rag_db.py`) – days, in the background; stop and continue any time (`RAG_DB\_progress.json`). Books already added are searchable immediately.
4. When it is done: ⚙ Settings → auto-add to RAG **on**, and Local-Rag in Jan with the settings from 5.3.

Protection: the database records its model (`RAG_DB\_model.json`); the scripts refuse to add a book with a different model.

---

## 17. Learn – one knowledge file per domain and Anki cards

When a domain's encyclopedia is written (or updated), panel step 6 **Export + cards + Anki** does everything; or:
```powershell
py learn.py --export Python      # Documents\_Knowledge\Python\_export\
py learn.py --cards Python       # the LLM writes cards; only new or changed pages are redone
py learn.py --anki Python        # _export\Python_cards.apkg
py learn.py --all Python         # all three
py learn.py --status Python
```
**Export** (`_export\`):
- `Python_knowledge.json` – every topic with section, sections, code examples (+ test result), figures, sources;
- `Python_knowledge.db` – the same as SQLite, with a full-text table `search` (other programs can query it);
- `Python_all.md` – all pages in one file in the order of the map, figures in `images\`.

**Cards** (`_cards\<topic>.json`, ~12 per page, `LEARN_CARDS_PER_PAGE`):
- *basic* – question → answer; *cloze* – fill in the blank;
- *code* – "what does this print?" – the answer is the **real output** of running the example (only examples that passed the
  code check; outputs that change every run, like times or addresses, are skipped).
Rules for Qwen: only facts from the page, one fact per card, the current way (outdated only as "what replaces X?").
Language: `LEARN_LANGUAGE` (default = the encyclopedia language).

**Code as pictures:** every code block on a card (Python, bash, SQL, YAML …) is drawn as a terminal-style picture with
syntax colours, so indentation and formatting are always right on the PC and the phone. A short shell command gets a
`$` prompt; program output is a separate "output" picture; lines longer than 88 characters wrap with `»`. The code is
also stored as hidden text, so Anki search still finds it. Typical card: *How do you show details of a directory itself?* →
picture `$ ls -ld <folder>` + one line of explanation. Settings: `LEARN_CODE_IMAGES=0` (text instead),
`LEARN_IMAGE_FORMAT` (`png` – sharpest for text, or `jpg`), `LEARN_CODE_STYLE` (`one-dark`, any Pygments style, e.g.
`github-dark`, `monokai`, `vs` for light), `LEARN_CODE_FONT_PX` (20), `LEARN_CODE_FONT` (path to a .ttf; default Consolas).
Pictures are rebuilt only when the code changes (`_export\anki_media\`).

**Anki:** double-click `Python_cards.apkg` (or Anki → File → Import). Decks `Knowledge::Python::<section>`, tags domain /
section / topic. Importing a newer package later **updates** the cards and keeps your review history. Anki on the phone:
sync through AnkiWeb.

---

## 18. Destileria – distil ALL knowledge of a domain, without repetition

The encyclopedia (chapter 10) writes pages from the best passages per topic. **Destileria** goes further: it reads
**every part of every book** of a domain, keeps every piece of knowledge **once**, merges what other books add,
checks the examples by running them and measures how complete the result is. The goal: clear, exact, checked
knowledge for learning (Anki) – instead of hundreds of books that repeat each other.

```powershell
py destileria.py --build-image          # once: Docker image for bash/Linux examples (destileria-bash)
py destileria.py --run Linux            # all steps; Ctrl+C any time – the next run continues
py destileria.py --status Linux
py destileria.py --step cards Linux     # one step only (extract|merge|review|verify|docs|coverage|links|write|cards)
py destileria.py --run Forex --sample 200          # try it: 200 chunks spread over all books, then all other steps
py destileria.py --run Forex --profile trading     # choose the profile (remembered for the domain)
py destileria.py --profiles                        # which profiles exist, which domain uses which
```
Panel: step 7. It does **not** need the RAG database, so it can run from PowerShell while the database is being
built (the panel runs one job at a time).

| Step | What happens |
|---|---|
| 1 Extract | Books newest first. Every chunk (~3,500 characters) is read **together with the related items already in the base**, like a person comparing a new book with their notes: same fact → only *confirmed* (+1 book), an extra detail → added to that item, otherwise a new item. The LLM lists the knowledge items of the kinds the **profile** defines (tech: command, option, function …; trading: term, indicator, pattern, strategy, rule, calculation …) – each with a key (`ls -d`, `indicator: rsi`), a question, a short answer and an example. A chunk that is ≥70 % the same text as one already read is skipped (status *duplicate*). **Second look** (`DISTILL_GLEAN=1`, default): the same text is read again together with what was just taken from it, and only what was missed is added – the first sample showed a single pass misses about half. Kinds outside the profile are mapped to the nearest one; topic spelling is unified (*Candlestick Patterns* = *candlestick patterns*), and existing topics are offered to the model so it reuses them. |
| 2 Merge | The same key from many books = one item. Different wording that adds something is merged by Qwen; newer books win; disagreements are flagged. Every item counts its books. |
| Review | The LLM checks every merged item against its own knowledge of the field. It only **flags** doubts (wrong / outdated / incomplete) with a suggested correction in `review.md` and ⚠ on the page – it never changes an item by itself. Items that are *not about the domain* (e.g. Jupyter setup in a Forex book) are left out of the pages and cards and listed in `review.md`. |
| 3 Verify | *(tech profile)* Every example runs in a fresh container with no network: bash in `destileria-bash` (Ubuntu + sample files: `docs/`, `notes.txt`, `logs/app.log`, `data.csv` …; `<folder>`, `<file>` … are replaced by them), Python in `knowledge-code`. The real output is stored. Examples that need the network, systemd, an editor or unknown values are marked *not runnable here*. |
| 4 Docs | *(tech profile)* Every command found in ≥ 2 books: its own `--help` (in the container) is compared with the items; useful options no book mentions are added, marked *from the documentation*. |
| 5 Coverage | Every chunk has a status (*extracted*, *duplicate*, *no knowledge*, *error*). A random 5 % of the read chunks is checked again: "is everything from this text in the base?" – missing items are added; the result is a percentage. |
| 6 Links | The LLM connects the items: **needs first** (prerequisite), **alternative**, **replaced by** (outdated → current), **part of**, **see also**. Only links to items that exist are kept. It also finds **the same knowledge under two keys** and merges them (the old key is remembered in `aliases.json`, so later books still confirm it). |
| 7 Write | Topics are grouped into sections and put in a **learning path**: a topic comes after the topics its items need; otherwise sections go from basics to advanced (`sections.json`, level 1–5, editable). → `pages\NNN_topic.md` (NNN = place in the path), `000_Index.md` (learning path + by section), `map.md` (diagram of the domain, Mermaid – VS Code / GitHub show it). Every item shows its books, its links, ✅ when the example ran, ⚠ when outdated. `review.md` lists what needs your decision. |
| 8 Cards | Every item is split by the LLM (role CARDMAKER) into **0–4 small cards, one fact each** – question → short answer, or fill in the blank – plus "what does this print?" cards for tested examples; in the learning order; `<domain>_destileria.apkg`. The rules for good cards (Wozniak's *20 rules of formulating knowledge*, Matuschak's *How to write good prompts*, with good/bad examples) are in their own file `app\card_rules.md` (`ROLE: CARDMAKER`, `ROLE: CARDCHECK`), separate from the distilling rules; profiles add their card hints under `## CARDS` – edit them freely. Every card is then **checked automatically**: answer longer than 20 words, yes/no question, vague "it/this", "the author/the book", two questions in one, answer already in the question, trivial or context-free cloze. Cards that fail go back to the model once with the problems named (`ROLE: CARDCHECK`); `cards_report.md` lists what still fails and questions that look alike. Cached per item (`cards_cache.json`): a new run only asks for new or changed items, and Anki keeps the review history. Panel step 6 runs only this step. |

**Two rule files – two different jobs:** `destileria_rules.md` = DISTILLING (books → one exact knowledge base): the general rules and the roles EXTRACTOR, MERGER, REVIEWER, LINKER,
TESTER, AUDITOR for every domain (one piece of knowledge per item, never invent, newer wins …). `card_rules.md` = FLASH CARDS (knowledge base → small Anki cards): CARDMAKER and CARDCHECK.

**Profiles** (`app\profiles\*.md`) add what is special for a kind of domain:

| Profile | Chosen for folders like | Items | Examples | Run in Docker |
|---|---|---|---|---|
| `tech` | Python, Linux, DevOps, AI, Win, archi, git, sql … | command, option, function, syntax, config, procedure, concept | runnable code | ✅ + `--help` |
| `trading` | Forex, trading, stocks, crypto, options … | term, concept, indicator, pattern, strategy, rule, risk, calculation, psychology, mistake | calculation with real numbers, trade setup | – (the REVIEWER checks the arithmetic) |
| `fitness` | fitness, sport, training, gym, yoga … | exercise, technique, muscle, principle, program, variable, nutrition, recovery, mistake, safety | sets × reps × load × rest | – |
| `philosophy` | philosophy, ethics, logic, stoicism … | concept, distinction, argument, position, objection, thought experiment, thinker, school | premises → conclusion, everyday illustration | – |
| `psychology` | psychology, cognitive, habits, CBT … | concept, theory, finding (with evidence), bias, model, technique | everyday situation | – |
| `general` | anything else | term, concept, fact, principle, method, procedure | short example | – |

The profile is chosen by the folder name (`--profiles` shows the choice); `--profile <name>` or the panel's
*Profile* menu overrides it and is remembered in `profile.json`. Each profile file has `## SETTINGS` (match words,
kinds, verify, docs, what a good example is, how keys are written, what to ask the text) and extra rules per role.
Edit a profile or copy it to make a new one – see `app\profiles\README.md`.

**Try first:** panel step 7 → *Try Destileria on a sample* (or `--sample 200`) reads 200 chunks spread over all
books and builds pages, map and cards from them – look at the result, adjust the profile if needed, then run the full
distillation; it continues where the sample stopped.

Files: `Documents\_Destileria\<domain>\` – `items.json` (the knowledge base), `ledger.jsonl` (status of every chunk),
`coverage.json`, `pages\`, `000_Index.md`, `map.md`, `review.md`, `profile.json`, `_cards\`, `<domain>_destileria.apkg`.
**Order in the panel:** 5 Destileria → 6 Anki cards from Destileria → 7 encyclopedia (optional quick overview with its own cards).

**Batches and your review (the normal way).** Panel step 5 → **Distil the next book(s) → review** (or
`--run <area> --books 1`) reads only the next book (newest first), merges what it teaches into the knowledge base,
checks and links it, and writes `batch_latest.md` (also `review\batch_NNN.md`): new items with question, answer, example
and source; what was added to existing items (before → added); what was only confirmed; what was merged; what the model
doubts; what is not about the area; and questions to check in Jan. Then it **stops**. You read it, look at the mind map,
ask Jan, and decide: **Approve the batch** (`--approve <area>`) – it is kept, the next batch may start and its items go
into the cards – or **Undo the batch** (`--undo <area>`) – everything it changed is taken back exactly (items, links,
which parts were read), so you can change the profile or the rules and run it again. A full run and a sample run are
batches too. No new batch and no cards while a batch waits.

**Mind map.** Panel step 5 → **Mind map** opens `mindmap.html` in its own window: area → sections → topics → items; put an
item in the center (search `ls`, or click) and its options stand around it, each with its answer 💡, example 🧪,
additions from other books ➕, ⚠ outdated notes and 🔗 links. Options hang under their command from the `part_of` links
or from the key (`ls -l` under `ls`). It is rewritten with every batch; `--mindmap <area>` rebuilds it.

**Your own areas.** Panel step 1 → **Add a knowledge area**: name (e.g. *Medicine*) and a profile – an existing one or
✨ a new one that the LLM drafts for this area (`--new-domain Medicine --new-profile`). It creates
`Input_Books\Medicine\` and `Documents\Medicine\`, writes `app\profiles\medicine.md` (plain text – read and correct it)
and remembers the choice. A fresh installation has no areas at all; the shipped profiles (tech, trading, fitness,
philosophy, psychology, general) are only starting points.


Settings: `DISTILL_PARALLEL` (8 Qwen calls at once), `DISTILL_GLEAN` (1 = second look, 0 = off; about twice the extract time), `DISTILL_LANGUAGE` (English), `DISTILL_AUDIT_PCT` (5),
`DISTILL_CHUNK_CHARS` (3500).
When the result is checked and good, the `.md` books and the RAG database can go to an archive (ZIP) – keep the archive,
so a future, better run can start again from it.

---

## 19. What this computer can run – hardware check and optional features

Everything below is **optional**. The panel decides nothing by itself: it tells you what the machine can do, you switch it on.

### 19.1 Hardware check
Panel step 8 → **What can this computer run?** (`py app\hardware.py`). Report: `Reports\hardware.md`.
It lists CPU, RAM, every graphics card with its memory, disk and Python, then for each option:
✅ runs well · 🟡 possible but slow · ❌ not here · 🟢 already on – and how to switch it on.
⚙ Settings shows the verdicts next to the GPU and PDF-engine choices. Run it again after a new card or driver.

| Option | Good when | Switch on |
|---|---|---|
| Embedding on the GPU | dedicated card with ≥ 4 GB (DirectML, any vendor) | step 4 → *Speed test on the GPU*, then ⚙ *Embedding runs on → GPU* |
| Docling PDF engine | NVIDIA ≥ 6 GB (fast); CPU with ≥ 16 GB RAM and 8 threads (slow); Python 3.12/3.13 | step 8 → *Install the Docling PDF engine*, then ⚙ *PDF engine* or step 1 → *Re-convert one book* |
| Local reranker | ≥ 8 GB RAM | step 8 → *Download the local reranker* (14.1) |
| Local backup LLM | NVIDIA ≥ 14 GB (14B Q4) | Jan / LM Studio – the server's Qwen stays the main brain |

### 19.2 Docling – tables and scans
Docling (IBM, MIT licence) understands page layout, rebuilds **tables as tables** and OCRs scanned pages with its own
models; on an NVIDIA card about 1–3 s per page. Install once from the panel (~3 GB: PyTorch with CUDA + Docling; its
models, ~0.5 GB, land in `Models\docling` on the first book).
- **All new PDFs:** ⚙ Settings → *PDF engine* → Docling (`PDF_ENGINE=docling`). Fitness books keep the standard engine
  (it saves the exercise images).
- **One existing book:** step 1 → *Re-convert one book* → part of the PDF name. The original is taken from `Input_Books`
  or `Input_Done`, the old Markdown is moved to `MCP\Backup\reconvert\`, then cleanup and RAG run as for a new book.
  CLI: `py app\books_mcp_server.py --reconvert "Encyclopedia of Chart Patterns" [--engine docling|standard]`.
- If Docling fails on a book (not installed, out of memory), that book is converted with the standard engine.
- Page markers (`<!-- page N -->`) are written exactly as by the standard engine.

### 19.3 Page numbers in answers
PDF books keep `<!-- page N -->` markers through conversion and cleanup (1,076 of 1,314 books already have them – nothing
to redo). The Books server has the tool **find_page(book, passage)**: Qwen calls it with the `filePath` of a search hit and
gets *Book – page N of M · section*. It also works with paths from the old computer.
Destileria writes *📖 Book p. N · Book p. N* under every item (also for items distilled earlier – the next *write* adds them).
CLI: `py app\cite.py "<book>" "<passage>"`.

### 19.4 Jan: answers only from the books
`app\jan_assistant_prompt.md` holds instructions for Jan → Assistants → Instructions: search first, answer only from the
passages, cite *(Book, p. N)* with find_page, and say plainly *"This is not in your books"* when nothing fits.

### 19.5 Measuring quality
Panel step 8 → **Measure search & answer quality** (`py app\evaluate.py`). Report: `Reports\eval_report.md`,
history: `Reports\eval\history.jsonl`.
1. The first run writes a **fixed** set of ~40 test questions (English + Serbian) from random passages of books in the
   RAG database (`Reports\eval\questions.json`). Later runs reuse it, so numbers are comparable. `--questions 80` adds more.
2. **Search:** hit@1, hit@5 and MRR – is the passage the question came from found, and how high – without and with the
   reranker. **Page:** is the found page the right one (±1).
3. **Answers** (20 questions, `--answers 0` to skip): Qwen answers only from the top 5 passages or says NOT IN THE BOOKS;
   a second call checks every claim. Watch **"Confident but NOT supported"** – it should stay low.
Every number shows the change against the previous run. Run it before and after a change (reranker, keyword weight,
re-converted books, a new database) and keep what makes the numbers better.

---

## 20. The app: pages, Settings, everything in one folder

### 20.1 First start on a computer
Double-click **`Setup_LocalRAG.bat`** in the MCP folder. It downloads into `MCP\runtime\`, without installing anything
into Windows:
- **Python** (3.12, through uv), then the **Python packages**;
- **Node.js** (latest LTS), then the **Node packages** (mcp-local-rag 0.23.5, filesystem server), cached in the folder so
  later starts work offline;
- **Tesseract OCR** (a copy of an installed one, or the official installer into the folder) with English, Serbian and
  Croatian language data.

It ends with the **LocalRAG** shortcut. Run it again any time to repair. Every part can also be downloaded or repaired
later from ⚙ Settings → **Components**. Docker Desktop is the only optional tool installed separately.

### 20.2 Pages
| Page | What it shows |
|---|---|
| Overview | books, cleaned, searchable, text chunks, distilled; the pipeline (click a step); the next step with its button; health (LLM, search model, Docker, disk) |
| Library | every area with a progress bar; tools for new books, duplicates, cleanup and the RAG database |
| Jobs | the running job (stages, progress, output, Stop) and the history |
| Knowledge | one card per area: distil, read the review, approve / undo, mind map, Anki cards; all Destileria, card and encyclopedia tools |
| Quality | results of *Measure search & answer quality* and how they change over time; checks & tools |
| Search test | ask the RAG database directly – book, page, section, passage |
| Settings | every option, by tab |

Explanations sit behind the **i** buttons (click or hover); the screen shows only names and controls.

### 20.3 Settings
- **One file:** `MCP\settings.json`. Every script reads it at start; paths inside the MCP folder are stored relative,
  so the folder can move. Order: value set in Settings → Windows environment (`setx`) → default.
  The first start takes over `app\panel_settings.json` and the LLM address from `setx`.
- **LLM:** any number of servers (data centre, Ollama, LM Studio, any OpenAI-compatible); *Load models*, *Test connection*;
  the one marked IN USE is used everywhere. *Qwen: thinking off* sends Qwen's switch – untick it for servers that refuse
  unknown fields (OpenAI).
- **API keys** are stored encrypted for your Windows user in `MCP\secrets.dat` (DPAPI) – never in settings.json, never in
  a chat app, never shown again. On another computer or user they must be entered again.
- A dot before a name = changed and not saved yet. **Reset** = back to the default. Settings marked **rebuild** need the
  RAG database built again. After a change the panel says when the servers in your chat app must be restarted.
- **Look:** dark or light theme, three text sizes (kept by this window).

### 20.4 Chat apps
⚙ Settings → **Chat apps**: **Connect** writes LocalRAG's four servers (books, knowledge, local-rag, filesystem) into
**Jan** or **Claude Desktop** (close the app first; its previous file stays next to it as `*.before_localrag_<date>.json`).
**Cherry Studio** keeps its settings in its own database: *Copy server list*, then in Cherry Studio Settings → MCP Servers →
Add → Import from JSON. The chat apps get only "this folder's Python + a script" – folders, model, keyword weight,
reranker and the LLM all come from Settings when the server starts. Values that were typed into Jan before (e.g. the
keyword weight, the LLM address) move into Settings the first time.

