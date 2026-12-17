# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- **New app look** (dark/light, three text sizes): Overview (numbers, clickable pipeline, next step, health), Library, Jobs, Knowledge (per-area Destileria cards with review/approve/undo/mind map/cards), Quality (charts from `evaluate.py`), Search test (book, page, passage), Settings. Explanations behind *i* buttons instead of text on screen.
- **Every setting in the GUI** (`config.py`, `settings_api.py`): ~80 settings in tabs, validated, stored in `settings.json` (relative paths); LLM profiles with model list and connection test; keys encrypted with DPAPI in `secrets.dat`; `setx` values and the old `panel_settings.json` are taken over.
- **Everything in one folder** (`components.py`, `Setup_LocalRAG.bat`): Python (uv), packages, Node.js LTS, Node packages (offline cache), Tesseract with language data downloaded into `MCP\runtime`; status and download buttons in Settings → Components.
- **Chat apps in one click** (`clients.py`, `mcp_launch.py`): Jan and Claude Desktop written with backup, Cherry Studio via JSON import; entries hold no keys or settings.
### Changed
- mcp-local-rag is pinned to 0.23.5 everywhere (works offline from the folder's cache).
- Qwen's "thinking off" field is a per-LLM option (OpenAI and similar servers refuse it).
- **Jan MCP settings move along:** *Prepare for moving* saves Jan's `mcp_config.json` without keys; *Make Jan MCP settings for this computer* / *Write the Jan MCP settings* (`move_pc.py --jan-config / --jan-write`) rebuild it with this computer's Python, Node.js and folders, keep your other servers and tuned search settings, back up Jan's file first; *Check this computer* reports Jan servers with old paths.
- **Hardware check** (`app/hardware.py`, panel step 8): CPU, RAM, graphics cards and VRAM, disk, Python → per option ✅/🟡/❌/🟢 with how to switch it on; verdicts shown in ⚙ Settings.
- **Docling PDF engine** (optional): `PDF_ENGINE=docling` or *Re-convert one book* (`--reconvert`, old Markdown moved to `MCP\Backup\reconvert`); install button gated by the hardware check; falls back to the standard engine.
- **Page numbers in answers:** `cite.py` + Books MCP tool `find_page`; Destileria lists *Book p. N* under every item (chunk ids unchanged).
- **Quality measurement** (`app/evaluate.py`, panel step 8): fixed question set from your books, hit@1/hit@5/MRR with and without reranker, correct page, grounded vs unsupported answers, compared with the previous run.
- `app/jan_assistant_prompt.md`: Jan instructions for answers only from the books, with *(Book, p. N)*.
- **Moving to another computer** (`app/move_pc.py`, panel step 8): *Prepare for moving* (counts every folder, writes `MOVE_INFO.json` and the exact USB copy command), *Check this computer after moving* (tools, packages, GPU, folders compared with the old computer, RAG database paths, to-do list), *Fix paths after moving* (rewrites only the book paths in the RAG database and the state files – no re-embedding; `--dry-run`) and *Undo path fix* (LanceDB version restore + JSON backups). `install.ps1` runs the check automatically after a move and prints the filesystem server for Jan too.
- GPU speed test measures the database's own precision (q8) first, then fp16; works for NVIDIA/AMD/Intel through DirectML. An existing database keeps its precision automatically.
- **Local reranker** (`app/rerank.py`): bge-reranker-v2-m3 (multilingual, int8) re-orders every search on the CPU, without the LLM server. Runs in Python (onnxruntime) or, where onnxruntime has no wheels (Python 3.15), in Node.js through the transformers.js that mcp-local-rag already installs. Falls back to the LLM reranker, then to the original order.
- Panel step 8: *Download the local reranker*, *Test the reranker*, *Tune search* (keyword weight × rerankers, measured on your books).
- Benchmark: `--rerankers local,llm` and `--weights` options, seconds per search in the report.

- **Destileria profiles** (`app/profiles/`): tech, trading, fitness, philosophy, psychology, general – item kinds, what to ask the text, extra rules per role, what a good example is, whether examples run in Docker. Chosen by folder name, or `--profile` / panel menu (remembered per domain).
- **Links between items** (new LINKS step): requires, alternative_to, replaced_by, part_of, see_also. Pages, index and Anki cards follow a **learning path** (prerequisites first); `map.md` draws the domain as a Mermaid diagram.
- Destileria **second look** at every chunk (finds what the first pass missed), **merging of the same knowledge under two keys** (aliases keep later confirmations), **off-topic** items kept out of pages/cards, unified topic spelling and kinds, sections ordered from basics to advanced in the learning path.
- `--sample N` and the panel button *Try Destileria on a sample* for a quick trial run; `--profiles` lists profiles and domains.

- **Small cards** from Destileria: every item is split into 0–4 one-fact cards (CARDMAKER role built on Wozniak's 20 rules and Matuschak's prompt principles, with good/bad examples; per-profile hints), then **screened by rules** (too long, yes/no, vague reference, compound, answer in question, trivial cloze …) with one repair round (CARDCHECK) and `cards_report.md`; cached per item.

- **Batches with review**: `--books N` reads the next book(s), writes `batch_latest.md` and waits; `--approve` / `--undo` (exact rollback). Panel buttons in step 5.
- **Mind map** (`mindmap.html`, ECharts radial tree): item in the center, options around it, answer/example/additions/links on the branches; search and re-centering.
- **Your own knowledge areas**: panel *Add a knowledge area* / `--new-domain NAME [--new-profile]` creates the folders and a profile drafted by the LLM.
- Glossary at the top of GUIDE.md.

### Changed
- Panel order: 5 Destileria → 6 Anki cards from Destileria → 7 encyclopedia (optional).
- `destileria_rules.md` is domain-neutral; tech-specific rules moved to `profiles/tech.md`.
- `rerank_qwen.py` is now a thin wrapper around `rerank.py` (old Jan settings keep working).

## [0.1.0] – 2026-12-15

First public version.

### Added
- **Conversion** of PDF (text and scanned, Tesseract OCR), EPUB, HTML, `.py`, `.sh` and `.ipynb` into cleaned Markdown. Code is detected by font and fenced, figures are linked, and fitness images are stored in SQLite.
- **Cleanup rules v7:** headers, footers, index and contents removed; paragraphs joined; listing numbers stripped. Broken code is repaired by an LLM, and a repair is accepted only if the tokens stay the same. The originals are kept in `_original_md.zip`.
- **Duplicate detection** by content, with a side-by-side review in the panel. Duplicates are moved, never deleted.
- **RAG database** via mcp-local-rag with `multilingual-e5-large` (q8, CPU), a resumable builder, an embedding benchmark and an optional LLM reranker.
- **Knowledge:** an encyclopedia with one page per topic, merged from all books of a domain. Newer editions win, outdated approaches are marked, and code examples are tested.
- **Learn:** export to JSON, SQLite or Markdown, and Anki decks with highlighted code cards.
- **Destileria:** a pass over every chunk of a domain. Items are kept once, with confirmations and sources counted. It has extractor, merger, reviewer, tester and auditor roles. Examples run in a Docker sandbox, `--help` documentation is checked, and coverage is audited.
- **Control panel:** a local web UI in its own window, with next-step hints, one job at a time, and a job history in `Logs/`.
- **MCP servers** for Jan, Claude Desktop and other MCP clients.
- A Windows installer (`app/install.ps1`) with a desktop shortcut.
- A Serbian user guide in `docs/USER_GUIDE_sr.md`.

[Unreleased]: https://github.com/nsimic2022/localrag/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/nsimic2022/localrag/releases/tag/v0.1.0
