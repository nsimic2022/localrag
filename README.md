# LocalRAG

**Turn a shelf of technical books into a searchable knowledge base, a single encyclopedia and Anki cards, all on your own computer.**

LocalRAG converts PDF, EPUB, HTML, notebooks and scripts into clean Markdown. It removes duplicate books and builds a local vector database. MCP servers give an assistant such as [Jan](https://jan.ai) or Claude Desktop search over your library. The Destileria step distils hundreds of books into one tested, de-duplicated reference per domain. Everything has a point-and-click control panel, and every step also runs from the command line.

[![CI](https://github.com/nsimic2022/localrag/actions/workflows/ci.yml/badge.svg)](https://github.com/nsimic2022/localrag/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Platform: Windows | Linux](https://img.shields.io/badge/platform-Windows%20%7C%20Linux-lightgrey)

![LocalRAG control panel](docs/img/panel.png)

---

## Why

You own 300 books about Python, Linux and AI. Every one explains `git rebase` or list comprehensions again, a little differently, and some of their code examples are broken. Finding things in them is slow, and so is learning from them.

LocalRAG works through them for you:

| Step | What you get |
|---|---|
| **Convert** | Clean Markdown from PDF (text and scanned, with OCR), EPUB, HTML, `.py`, `.sh`, `.ipynb`. Code is recognised by its font and fenced. Running headers, indexes and tables of contents are removed. |
| **Repair code** | Broken indentation is fixed and code is formatted with PEP 8. An LLM is used only for code that does not parse, and its answer is accepted only if the tokens stay the same. |
| **De-duplicate** | Duplicate books are found by content (editions, renamed copies) and moved aside, never deleted. |
| **Search** | A local vector database ([mcp-local-rag](https://www.npmjs.com/package/mcp-local-rag), LanceDB, `multilingual-e5-large`) that your assistant searches over MCP. Hybrid (meaning + exact words) search, re-ordered by a local multilingual reranker (bge-reranker-v2-m3) or the LLM. |
| **Encyclopedia** | One merged page per topic built from all books, with code examples run in a sandbox. |
| **Review** | Destileria works batch by batch (e.g. one book): it writes a review of what it added, then waits for you to approve or undo it. A radial **mind map** shows the distilled knowledge (`ls` in the center, its options around it, each with explanation, example and additions). |
| **Learn** | Every item becomes 1–4 small Anki cards (one fact each), checked against the rules of good cards. Export to JSON, SQLite or Markdown too. |
| **Destileria** | Profiles for tech, trading, fitness, philosophy, psychology and general books decide what counts as knowledge. Goes through every chunk of every book once. Each command, option or idea is kept once, confirmations and sources are counted, new details are merged in, and examples are tested in Docker. Coverage is measured. Items are linked (needs first, alternative, replaced by), so pages and cards follow a learning path, with a map of the domain. The result is a clean reference and a deck of cards. |

Everything except the LLM runs on a normal laptop CPU, and no GPU is needed. The LLM can be any OpenAI-compatible server: Jan, llama.cpp, vLLM, Ollama or LM Studio, locally or on your own server. Conversion, cleanup, embeddings and search work without it.

## How it works

```mermaid
flowchart LR
    A[Input_Books/&lt;domain&gt;<br/>PDF · EPUB · HTML · py · ipynb] -->|books_mcp_server.py<br/>PyMuPDF · Tesseract<br/>or Docling (optional)| B[Documents/&lt;domain&gt;/*.md]
    B -->|clean_md.py<br/>rules + LLM for broken code| B
    B -->|mcp-local-rag<br/>multilingual-e5-large| C[(RAG_DB<br/>LanceDB)]
    C -->|MCP: query_documents| J[Jan / Claude Desktop / any MCP client]
    C -->|knowledge_mcp_server.py| K[Documents/_Knowledge<br/>one page per topic]
    B -->|destileria.py<br/>extract · merge · review · verify in Docker| D[Distilled reference<br/>+ review.md]
    K -->|learn.py| E[Anki .apkg · JSON · SQLite]
    D -->|learn.py| E
```

## Quick start (Windows)

**Requirements:** Windows 10/11, 16 GB RAM (32 GB recommended), about 60 GB free disk, [Python 3.10+](https://www.python.org/downloads/), [Node.js 18+](https://nodejs.org) and [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki). [Docker Desktop](https://www.docker.com/products/docker-desktop/) is optional (sandboxed code tests), and so is an OpenAI-compatible LLM server.

```powershell
git clone https://github.com/nsimic2022/localrag.git C:\LocalRAG
cd C:\LocalRAG
powershell -ExecutionPolicy Bypass -File .\app\install.ps1 -LlmUrl http://127.0.0.1:1337/v1/chat/completions
```

The installer:
- creates the data folders and installs the Python packages;
- checks Tesseract, Node.js and Docker;
- puts a **LocalRAG** shortcut in the project folder and on the Desktop;
- prints the exact MCP settings for Jan.

It deletes nothing and is safe to run again.

Then:

1. Panel step 1 → **Add a knowledge area** (e.g. *Medicine*; the LLM can draft a profile for it), then put the books into `Input_Books\<area>\`.
2. Double-click **LocalRAG** (if it is missing: `app\Make_Shortcut.bat`). The control panel opens in its own window.
3. Follow **Next steps** in the panel: *Convert new books*, then *Find duplicates*, then *Build the RAG database*, then *Write the encyclopedia* or *Destileria*.

The panel shows what to run next, and each button explains what it does, when to use it, why, and how long it takes. One job runs at a time, and every job's full output is saved in `Logs\`.

### Linux / macOS

All scripts are plain Python and the panel is standard-library only. On Linux run `python3 app/MCP_Panel.py` (CI tests run on Linux and Windows). The installer, the shortcut and the GPU option are Windows-only. macOS is untested; reports are welcome.

## Using it from an assistant (MCP)

Two stdio MCP servers ship with the project, and `mcp-local-rag` does the search:

| Server | Tools |
|---|---|
| `app/books_mcp_server.py` | `convert_all_books`, `convert_single_book`, `conversion_status`, `clean_existing_md`, `list_pending_books`, `rag_sync_missing`, `check_ocr_environment`, fitness image tools |
| `app/knowledge_mcp_server.py` | `make_topic_map`, `write_topic`, `write_all_topics`, `read_topic`, `knowledge_status`, `probe_search` |
| `npx -y mcp-local-rag` | `query_documents`, `ingest_file`, `list_files`, `delete_file`, `status` |

Example for any MCP client that uses the common `mcpServers` JSON format (Claude Desktop, and others). Jan takes the same values in *Settings → MCP Servers*:

```json
{
  "mcpServers": {
    "books": {
      "command": "python",
      "args": ["C:\\LocalRAG\\app\\books_mcp_server.py"],
      "env": { "JAN_API_URL": "http://127.0.0.1:1337/v1/chat/completions" }
    },
    "knowledge": {
      "command": "python",
      "args": ["C:\\LocalRAG\\app\\knowledge_mcp_server.py"]
    },
    "local-rag": {
      "command": "npx",
      "args": ["-y", "mcp-local-rag", "--db-path", "C:\\LocalRAG\\RAG_DB", "--cache-dir", "C:\\LocalRAG\\Models"],
      "env": { "BASE_DIR": "C:\\LocalRAG\\Documents", "MODEL_NAME": "Xenova/multilingual-e5-large" }
    }
  }
}
```

## Command line

Run these from `app\`. Every long job can be resumed: Ctrl+C stops it, and the next run continues where it stopped.

```powershell
py books_mcp_server.py --pending            # what is waiting
py books_mcp_server.py --convert-all        # convert + clean everything new
py build_rag_db.py                          # build / resume the vector database
py knowledge_mcp_server.py --map Python     # topic map for a domain
py knowledge_mcp_server.py --all Python     # encyclopedia: one page per topic
py destileria.py --build-image              # once: Docker image for bash examples
py destileria.py --run Linux                # distil a whole domain
py learn.py --anki Python                   # Anki deck
```

The full reference covers every option, the environment variables, cleanup rules, troubleshooting and moving to another computer. It is in **[GUIDE.md](GUIDE.md)**, with a Serbian user guide in [docs/USER_GUIDE_sr.md](docs/USER_GUIDE_sr.md).

## Configuration

Settings are environment variables, which can also be set from the panel's **Settings** dialog. The most important:

| Variable | Default | Meaning |
|---|---|---|
| `JAN_API_URL` | `http://127.0.0.1:1337/v1/chat/completions` | Any OpenAI-compatible chat endpoint |
| `JAN_MODEL` | *(automatic)* | Model name; empty means the server's model is used. Tested with Qwen3.6-35B-A3B |
| `JAN_API_KEY` | *(none)* | Bearer token, if your server needs one |
| `RAG_DTYPE` | `q8` | Embedding precision (`q8` on CPU) |
| `KNOWLEDGE_CODE_DOCKER` | `0` | `1` runs code examples in a locked-down Docker container |
| `MIN_FREE_GB` | `8` | Long jobs stop before the disk fills up |

The full list is in [GUIDE.md § 12](GUIDE.md#12-environment-variables).

## Project layout

```
LocalRAG\
  LocalRAG.lnk           shortcut → app\Start_Panel.bat (made by install.ps1)
  app\                   all code: panel, MCP servers, cleanup rules, Destileria, Dockerfiles
  docs\                  user guide (Serbian), screenshots
  Input_Books\           ← your books, one subfolder per domain
  Input_Done\            originals after conversion (moved, never deleted)
  Documents\             cleaned Markdown, encyclopedia, distilled output
  RAG_DB\  Models\       vector database and embedding model cache
  Logs\  Reports\        job output, duplicate and rejected-code reports
```

Only `app\`, `docs\` and the top-level files are in git. Your books and databases stay on your computer.

## Fits the machine it runs on

`app/hardware.py` (panel step 8 → *What can this computer run?*) reads the CPU, RAM, graphics cards and VRAM and says, per
optional feature, whether it runs well here: embedding on the GPU (DirectML: NVIDIA/AMD/Intel), the **Docling** PDF engine
(tables, layout, better OCR – fast with CUDA), the local reranker, a local backup LLM. Heavy features stay off on a laptop
and are one click away on a workstation. Thinking (Destileria, cards, answers) always goes to the LLM server you configure.

- **Page numbers in answers:** PDF page markers survive conversion and cleanup; the Books MCP tool `find_page` turns a
  search hit into *(Book, p. N)*, and Destileria lists *Book p. N* under every item.
- **Measured quality:** `app/evaluate.py` asks a fixed set of questions written from your books and reports hit@1/hit@5/MRR
  (with and without reranker, English and Serbian), correct page, and how many answers are *confident but unsupported* –
  compared with the previous run.

## Safety

- **Books are never deleted.** Duplicates and converted originals are moved. Original Markdown is kept in `Documents\_original_md.zip`, so files can be re-cleaned when the rules improve.
- **Code from books is treated as untrusted.** Destileria runs examples only in Docker, with no network, a read-only filesystem, dropped capabilities, and memory, CPU and process limits. The encyclopedia can use the same sandbox (`KNOWLEDGE_CODE_DOCKER=1`, recommended). See [SECURITY.md](SECURITY.md).
- **LLM output is checked.** Code repairs must parse and keep the same tokens. Distilled items record which books confirm them, and a reviewer role flags doubts instead of silently changing facts.
- **Local by default.** The panel listens on `127.0.0.1` only, and nothing is sent anywhere except to the LLM URL you configure.

## A note on content

LocalRAG is a tool for working with books **you own or are licensed to use**. Do not commit books, converted text or databases built from copyrighted material to a public repository. The `.gitignore` excludes them by default.

## Roadmap

- Measured reliability of the encyclopedia and Destileria output (search and answers are measured already: `evaluate.py`).
- A packaged portable release (zip with embedded Python).
- macOS testing.

Ideas and bug reports are welcome in [Issues](https://github.com/nsimic2022/localrag/issues).

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, tests and style, and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). Security issues: see [SECURITY.md](SECURITY.md).

## License

[Apache License 2.0](LICENSE). Third-party tools used at runtime keep their own licenses: PyMuPDF (AGPL-3.0 or commercial), Tesseract (Apache-2.0), mcp-local-rag (MIT), and the multilingual-e5-large model (MIT). Check PyMuPDF's license if you redistribute LocalRAG as part of a closed-source product.
