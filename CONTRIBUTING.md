# Contributing to LocalRAG

Thanks for helping. This project turns books into a local knowledge base, so most changes touch one of three areas:

- **conversion and cleanup**: `app/books_mcp_server.py`, `app/clean_md.py`;
- **knowledge and distillation**: `app/knowledge_mcp_server.py`, `app/destileria.py`, `app/destileria_rules.md`, `app/learn.py`;
- **the panel**: `app/MCP_Panel.py`, a single file with a standard-library HTTP server and inline HTML/JS.

## Setup

```bash
git clone https://github.com/nsimic2022/localrag.git
cd localrag
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r app/requirements.txt -r requirements-dev.txt
```

Tesseract, Node.js and Docker are needed only for the end-to-end paths (OCR, the RAG database, sandboxed code tests). The unit tests run without them and without an LLM.

## Before you open a pull request

```bash
ruff check .          # lint (config in pyproject.toml)
pytest                # unit tests in tests/
```

CI runs both on Linux and Windows, Python 3.10 and 3.12.

## Guidelines

- **Never delete user data.** Books, Markdown and databases are moved, archived or skipped, never removed. Any new destructive action must ask first in the panel (`confirm`) and in the CLI (`--force`).
- **Long jobs must resume.** Write state atomically (see `destileria._atomic_write`). Ctrl+C or a closed window must never corrupt state, and the next run continues.
- **The LLM is optional and untrusted.** Everything except LLM-specific steps must work with no LLM server. Check LLM output before using it, as the code-repair step does when it compares tokens.
- **Code from books is untrusted.** New code paths that execute examples must use the Docker sandbox (`--network none`, read-only, dropped capabilities, limits).
- **Cleanup rules are versioned.** If you change `clean_md.py` behaviour, bump `VERSION` in `clean_md.py` so files cleaned with older rules are redone from `_original_md.zip`. Add a test with a before/after sample.
- **Keep the panel dependency-free:** standard library only, no build step.
- **No personal data:** no paths with user names, internal hostnames, IPs or API keys in code, docs or tests.
- Keep the language of the UI and docs plain. Each panel button says *what / when / why / how long*.

## Adding a cleanup rule

1. Put a minimal failing sample in `tests/test_clean_md.py`, with the input text and the expected Markdown.
2. Change `clean_md.py`, then bump its `VERSION` (for example `v7` → `v8`).
3. Run it on real books with `py books_mcp_server.py --clean-existing` and look at `Reports/rejected_code_report.md`.

## Commit messages

Short imperative subject (`Fix duplicate detection for renamed EPUBs`), then a body if the *why* isn't obvious.

## Reporting bugs

Use the issue templates. Attach the job output from `Logs/jobs/` (the panel's *output* link) and say which LLM server and model you use. Please do not attach copyrighted book content. A few lines are enough.
