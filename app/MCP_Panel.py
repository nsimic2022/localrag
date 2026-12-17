#!/usr/bin/env python3
"""
MCP Panel – control dashboard for the book converter, cleanup, RAG and the Knowledge encyclopedia.

Start: double-click Pokreni_Panel.bat   (or:  py MCP_Panel.py)
Opens in the browser at http://127.0.0.1:8765 – reachable only from this computer.
No extra packages needed. Runs the same commands as PowerShell, one at a time,
and keeps the full output of every job in Logs\\.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

APP = Path(__file__).resolve().parent                                 # the scripts (MCP\app\)
MCP = APP.parent if APP.name.lower() == "app" else APP                # the data root (MCP\)


def _dir(base: Path, new: str, old: str) -> Path:
    """English folder name; the old Serbian one only if it still exists and the new one does not."""
    n, o = base / new, base / old
    return o if (o.exists() and not n.exists()) else n


DOCS = _dir(MCP, "Documents", "Dokumenti")
INPUT = _dir(MCP, "Input_Books", "Ulaz_Knjige")
KNOWLEDGE = _dir(DOCS, "_Knowledge", "_Znanje")
REPORTS = _dir(MCP, "Reports", "_reports")
DUP_PLAN = REPORTS / "duplicates_plan.json"
DUP_CHECK = REPORTS / "duplicates_check.json"
PANEL_DIR = MCP / "Logs" if (MCP / "Logs").exists() or not (REPORTS / "panel").exists() else REPORTS / "panel"
LOG_DIR = PANEL_DIR / "jobs" if PANEL_DIR.name == "Logs" else PANEL_DIR / "logs"
HIST = PANEL_DIR / "history.jsonl"
SETTINGS = APP / "panel_settings.json" if (APP / "panel_settings.json").exists() or APP != MCP else MCP / "panel_settings.json"
PORT = int(os.environ.get("MCP_PANEL_PORT", "8765"))
PY = sys.executable
BOOKS = str(APP / "books_mcp_server.py")
KNOW = str(APP / "knowledge_mcp_server.py")
BENCH = str(APP / "embedding_benchmark.py")
BUILD_DB = str(APP / "build_rag_db.py")
RERANK = str(APP / "rerank.py")
LEARN = str(APP / "learn.py")
DISTILL = str(APP / "destileria.py")
MOVE = str(APP / "move_pc.py")
HW = str(APP / "hardware.py")
EVAL = str(APP / "evaluate.py")
BOOK_EXT = {".pdf", ".epub", ".txt"}

# ---------------------------------------------------------------------------
#  Settings (passed to every job started from the panel)
# ---------------------------------------------------------------------------
DEFAULTS = {
    "JAN_API_URL": os.environ.get("JAN_API_URL", "http://127.0.0.1:1337/v1/chat/completions"),
    "JAN_MODEL": os.environ.get("JAN_MODEL", ""),
    "KNOWLEDGE_CODE_DOCKER": os.environ.get("KNOWLEDGE_CODE_DOCKER", os.environ.get("ZNANJE_KOD_DOCKER", "0")),
    "RAG_AUTO_INGEST": os.environ.get("RAG_AUTO_INGEST", "1"),
    "RAG_DB_PATH": os.environ.get("RAG_DB_PATH", ""),
    "RAG_MODEL_NAME": os.environ.get("RAG_MODEL_NAME", ""),
    "RAG_DTYPE": os.environ.get("RAG_DTYPE", ""),
    "RAG_DEVICE": os.environ.get("RAG_DEVICE", "cpu"),
    "PDF_ENGINE": os.environ.get("PDF_ENGINE", "standard"),
}


def load_settings() -> dict:
    s = dict(DEFAULTS)
    try:
        saved = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if "ZNANJE_KOD_DOCKER" in saved:                     # settings saved by the old Serbian panel
            saved.setdefault("KNOWLEDGE_CODE_DOCKER", saved.pop("ZNANJE_KOD_DOCKER"))
        s.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except Exception:
        pass
    return s


def save_settings(d: dict) -> None:
    s = load_settings()
    for k in DEFAULTS:
        if k in d:
            s[k] = str(d[k]).strip()
    SETTINGS.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


def domains() -> list:
    return sorted(p.name for p in DOCS.iterdir() if p.is_dir() and not p.name.startswith("_")) if DOCS.exists() else []


def topics(domain: str) -> list:
    try:
        d = json.loads((KNOWLEDGE / domain / "_topic_map.json").read_text(encoding="utf-8"))
        return [{"id": t["id"], "name": t["name"], "section": s.get("name", "")}
                for s in d.get("sections", []) for t in s.get("topics", [])]
    except Exception:
        return []


# ---------------------------------------------------------------------------
#  Actions – each: what it does, when, why, how long, which command
# ---------------------------------------------------------------------------
def _dom(p):
    o = str(p.get("domain", ""))
    if o not in domains():
        raise ValueError(f"Unknown domain: {o!r}")
    return o


def profiles() -> list:
    d = APP / "profiles"
    order = ["tech", "trading", "fitness", "philosophy", "psychology", "general"]
    names = [f.stem for f in d.glob("*.md") if f.stem.lower() != "readme"] if d.exists() else []
    return sorted(names, key=lambda n: (order.index(n) if n in order else 99, n))


def _prof(p) -> list:
    v = str(p.get("profile", "") or "")
    if not v:
        return []
    if v not in profiles():
        raise ValueError(f"Unknown profile: {v!r}")
    return ["--profile", v]


def _area(p) -> list:
    name = str(p.get("name", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,40}", name):
        raise ValueError("Name: letters, digits, space, - or _ (e.g. Medicine, History, Military)")
    prof = str(p.get("newprofile", "") or "")
    if prof == "__new__":
        return ["--new-domain", name, "--new-profile"]
    if prof and prof not in profiles():
        raise ValueError(f"Unknown profile: {prof!r}")
    return ["--new-domain", name] + (["--profile", prof] if prof else [])


def _book(p) -> str:
    b = str(p.get("book", "")).strip()
    if not (3 <= len(b) <= 150) or any(c in b for c in "\r\n\t\"<>|*?"):
        raise ValueError("Book: write part of the PDF file name (at least 3 letters)")
    return b


def hw_options() -> list:
    """Verdicts from the last hardware check (Reports\\hardware.json) – shown in ⚙ Settings."""
    try:
        return json.loads((REPORTS / "hardware.json").read_text(encoding="utf-8")).get("options", [])
    except Exception:
        return []


def _books(p) -> list:
    try:
        n = int(p.get("books") or 1)
    except (TypeError, ValueError):
        raise ValueError("Books must be a number")
    return ["--books", str(max(1, min(50, n)))]


def _topic(p, o):
    t = str(p.get("topic", ""))
    if t not in {x["id"] for x in topics(o)}:
        raise ValueError(f"Unknown topic: {t!r}")
    return t


def _int(p, k, lo, hi, d):
    try:
        v = int(p.get(k, d))
    except Exception:
        v = d
    return max(lo, min(hi, v))


SECTIONS = [
    ("1", "New books", "When you drop new books into Input_Books\\<domain>\\ (e.g. Input_Books\\Python\\, AI, Linux, fitness)."),
    ("2", "Duplicates", "After a larger batch of new books – so the same book (or an older edition) is not in the database twice."),
    ("3", "Clean up existing Markdown", "Usually once, or when Claude improves the cleanup rules (new rules version)."),
    ("4", "RAG database (search in Jan)", "Make sure every book in Documents is in the database that Qwen in Jan searches."),
    ("5", "Destileria – all knowledge of a domain, once", "Reads every part of every book of a domain: every piece of knowledge once, merged from all books, checked, linked, in learning order → clean pages. Try a sample first, then the full run."),
    ("6", "Anki cards – learn the distilled knowledge", "After Destileria: every item is split into 1–4 small cards (one fact each), in the learning order. Run again after Destileria added items – unchanged items keep their cards and your review history."),
    ("7", "Encyclopedia – quick overview (optional)", "One readable page per topic, written from search results (faster, less complete than Destileria) – with its own export and cards."),
    ("8", "Checks & tools", "When something does not work, after moving to another PC, or when the Docker image changes."),
]

ACTIONS = {
    # 1 – new books
    "new_area": dict(section="1", name="Add a knowledge area (your own folder)", duration="seconds; ~30 s with a new profile", vpn=False,
                     params=["name", "newprofile"],
                     what="Creates Input_Books\\<name>\\ and Documents\\<name>\\ for a new area of books (e.g. Medicine, History, "
                          "Military) – every list in the panel shows it at once. Choose how Destileria should read it: an existing "
                          "profile, or a NEW profile that the LLM drafts for this area (plain text in app\\profiles\\, edit it).",
                     when="Before you put books of a new area into Input_Books.",
                     why="Your own areas, not the author's; each area gets rules that fit it.",
                     cmd=lambda p: [PY, DISTILL] + _area(p)),
    "reconvert": dict(section="1", name="Re-convert one book (e.g. with Docling for its tables)", duration="1–3 s per page on an NVIDIA card; CPU 5–20 s",
                      vpn=True, params=["book"],
                      confirm="Converts this one book again from its original PDF (Input_Books or Input_Done) with the Docling "
                              "engine, cleans it and puts it into the RAG database again. The old Markdown is moved to "
                              "MCP\\Backup\\reconvert (not deleted). Continue?",
                      what="For a book whose tables or scanned pages came out badly: Docling rebuilds tables as real tables and "
                           "reads scans better. Page numbers are kept. Falls back to the standard engine if Docling is not installed.",
                      when="After 'Install the Docling PDF engine' (step 8), for single important books (e.g. Bulkowski).",
                      why="Tables stay tables – Destileria and Jan then read the numbers correctly.",
                      cmd=lambda p: [PY, BOOKS, "--reconvert", _book(p), "--engine", "docling"]),
    "pending": dict(section="1", name="List books waiting", duration="seconds",
                    what="Lists books in Input_Books that do not have their Markdown file yet.",
                    when="Before converting, to see what will be done.", why="Read-only – changes nothing.",
                    cmd=lambda p: [PY, BOOKS, "--pending"]),
    "convert": dict(section="1", name="Convert new books", duration="2–6 min per book (scanned books longer)", vpn=True, stages="convert",
                    what="PDF/EPUB/TXT → Markdown (OCR if needed) → text & code cleanup (Qwen) → added to the RAG database.",
                    when="Every time you add books. Already converted books are skipped.",
                    why="Without this, new books are not searchable. Stops by itself if the disk gets full.",
                    cmd=lambda p: [PY, BOOKS, "--convert-all"]),
    "move_done": dict(section="1", name="Move finished books to Input_Done", duration="seconds",
                     what="Moves original books that are converted and cleaned from Input_Books to Input_Done (nothing is deleted).",
                     when="After converting.", why="So Input_Books only contains what is still waiting.",
                     cmd=lambda p: [PY, BOOKS, "--move-done"]),
    # 2 – duplicates
    "dup_find": dict(section="2", name="Find duplicates", duration="~10–20 min for all books",
                     what="Compares the content of ALL books at once (all domains, so the same book saved in two domains is "
                          "found too) and proposes which copy stays. Moves nothing.",
                     when="After a larger batch of new books.",
                     why="Copies clutter search results and falsely boost “confirmed in N books”.",
                     cmd=lambda p: [PY, BOOKS, "--duplicates"],
                     file=f"{REPORTS.name}/duplicates_report.txt"),
    "dup_review": dict(section="2", name="Review duplicates side by side", duration="your time", ui="dup",
                       what="Every proposed pair next to each other (size, year, edition, beginning and middle of the text). "
                           "Approve, reject or swap which copy stays. Pairs “to check manually” can be added here too.",
                       when="After “Find duplicates”, before “Apply”.",
                       why="Only approved pairs are moved – nothing happens to a book you did not approve."),
    "dup_apply": dict(section="2", name="Apply approved duplicates", duration="a few minutes",
                      confirm="Moves only the APPROVED copies to _duplicates\\ and removes them from the RAG database. "
                              "The copy marked “keep” stays in Documents (possibly under a different name or in a different folder). Continue?",
                      what="Moves approved copies to _duplicates\\ and removes them from RAG (files are kept and can be restored).",
                      when="After reviewing.", why="Clean database – one best copy per book.",
                      cmd=lambda p: [PY, BOOKS, "--duplicates-apply"]),
    # 3 – cleanup
    "text_check": dict(section="3", name="Check text quality (all books)", duration="2–5 min",
                       what="Reads every book and lists what is wrong in the text, with examples: words broken at line ends "
                            "(\"per‐ sonal\"), wrong characters (\"donâ€™t\", \"�\"), letter-spaced words, left-over page headers, "
                            "merged paragraphs, bad OCR. Each book gets a score; the worst are listed first.",
                       when="After converting new books, or when search finds strange text.",
                       why="See which books are bad – and which problems the cleanup fixes by itself. Read-only.",
                       cmd=lambda p: [PY, str(APP / "text_check.py")], file=f"{REPORTS.name}/text_quality.md"),
    "clean": dict(section="3", name="Clean up existing Markdown", duration="~1.5 min per book that needs it", vpn=True, stages="clean",
                  what="Checks ALL books and cleans only those not yet processed with the latest rules (from the originals); re-adds them to RAG. "
                       "Books cleaned earlier only get the quick text fixes (broken words, wrong characters) – no LLM needed for those.",
                  when="Once, or after a new rules version. Already cleaned files are skipped.",
                  why="Clean text and valid code → better search and better encyclopedia.",
                  cmd=lambda p: [PY, BOOKS, "--clean-existing"]),
    "add_figures": dict(section="3", name="Add figures to older books", duration="~10–60 s per book",
                        stages="clean",
                        what="All books converted before figures were kept: takes diagrams/charts from the original PDF (Input_Done) "
                             "and links them under the right page. The text is not changed.",
                        when="Once, BEFORE building the RAG database. Books that already have images are skipped.",
                        why="The encyclopedia can then show the important figures from the books.",
                        cmd=lambda p: [PY, BOOKS, "--add-figures"]),
    "rejected": dict(section="3", name="Rejected code report", duration="seconds",
                     what="Code blocks Qwen was not allowed / not able to fix, grouped by reason and book.",
                     when="After cleanup, to improve the rules together with Claude.", why="Feedback loop for the rules.",
                     cmd=lambda p: [PY, BOOKS, "--rejected-report"]),
    # 4 – RAG
    "rag_missing": dict(section="4", name="What is missing in RAG", duration="10–60 s",
                        what="Markdown files in Documents that are not in the RAG database.",
                        when="After converting/cleanup, or when Qwen cannot find a book.",
                        why="Should be 0.", cmd=lambda p: [PY, BOOKS, "--rag-missing"]),
    "rag_ingest": dict(section="4", name="Add what is missing", duration="1–3 min per book", stages="rag",
                       what="Adds all missing Markdown files to the RAG database. Deletes nothing.",
                       when="When “What is missing” shows more than 0 (e.g. after the disk was full).",
                       why="So every book is searchable.", cmd=lambda p: [PY, BOOKS, "--rag-ingest-missing"]),
    "db_speed_test": dict(section="4", name="New database: speed test of the better model (2 books)", duration="10–30 min (first time also downloads the model)",
                     what="Loads multilingual-e5-large (100 languages incl. Serbian), puts 2 books into a throw-away test database, "
                         "measures speed and estimates how long the whole new database will take and how big it will be.",
                     when="Before building the new database.", why="Checks that the model works on this computer and gives real numbers.",
                     stages="rag", cmd=lambda p: [PY, BUILD_DB, "--test"]),
    "db_speed_test_gpu": dict(section="4", name="Speed test on the GPU (NVIDIA/AMD/Intel, DirectML)", duration="10–40 min",
                     what="The same 2-book test with the model on the graphics card, twice: (1) in the precision of your RAG "
                          "database (q8) – usable at once for new books, nothing rebuilt; (2) in fp16 – often faster on a GPU, "
                          "but only for a NEW database. Compare the chunks/s with the CPU test.",
                     when="On a computer with a strong graphics card (e.g. NVIDIA 16 GB), after the CPU speed test.",
                     why="If (1) is clearly faster: ⚙ Settings → Embedding runs on → GPU, and every new book is embedded on the GPU.",
                     stages="rag", cmd=lambda p: [PY, BUILD_DB, "--test", "--gpu"]),
    "db_build": dict(section="4", name="Build the RAG database (multilingual-e5-large)", duration="days – runs in the background, resumable", stages="rag",
                     confirm="Builds MCP\\RAG_DB from all Markdown in Documents with multilingual-e5-large. This takes days; "
                             "you can stop it any time and it continues where it stopped. Books already added are searchable in Jan right away. Continue?",
                     what="All books + encyclopedia pages into a new database with the better model. Shows the remaining time after every book.",
                     when="After all books are converted and duplicates removed.", why="Better and multilingual search (questions in Serbian, Serbian books).",
                     cmd=lambda p: [PY, BUILD_DB]),
    # 5 – Knowledge
    "k_status": dict(section="7", name="Encyclopedia status", duration="seconds", params=["domain"],
                     what="How many topics are done, waiting or failed; list of topics.", when="Any time.", why="Overview.",
                     cmd=lambda p: [PY, KNOW, "--status", _dom(p)],
                     file_fn=lambda p: f"{DOCS.name}/{KNOWLEDGE.name}/{p.get('domain', '')}/000_Index.md"),
    "k_update": dict(section="7", name="Update encyclopedia (one click)", duration="a few minutes + ~2–3 min per new/refreshed topic", vpn=True,
                     params=["domain"], stages="knowledge",
                     confirm="Qwen checks the books added since the encyclopedia was made, adds the missing topics to the map, "
                             "marks pages worth refreshing and then writes all of them. Continue?",
                     what="All three steps below at once: find what the new books add → add the topics → write the new and refreshed pages.",
                     when="After adding books to a domain that already has an encyclopedia.", why="Keeps the encyclopedia complete with one click.",
                     cmd=lambda p: [PY, KNOW, "--update", _dom(p)]),
    "k_new": dict(section="7", name="What do the new books add?", duration="1–2 min", vpn=True, params=["domain"],
                   what="Compares chapters of books added since the encyclopedia was made with the existing topics: "
                       "🆕 missing topics and 🔄 pages worth refreshing. Changes nothing.",
                   when="After adding books (and removing duplicates).", why="Tells you whether the encyclopedia needs updating.",
                   cmd=lambda p: [PY, KNOW, "--new-topics", _dom(p)]),
    "k_new_apply": dict(section="7", name="Apply: add topics + mark pages to refresh", duration="1–2 min", vpn=True, params=["domain"],
                         confirm="Adds the suggested new topics to the topic map and marks pages for refresh "
                                 "(Qwen evaluates again). Afterwards run “Write missing topics”. Continue?",
                         what="Same as above, but writes the new topics into the map and marks pages for rewriting.",
                         when="When you agree with the suggestion.", why="Preparation for “Write missing topics”.",
                         cmd=lambda p: [PY, KNOW, "--new-topics", _dom(p), "--apply"]),
    "k_all": dict(section="7", name="Write missing topics", duration="~2–3 min per topic", vpn=True, params=["domain"], stages="knowledge",
                  what="Writes all unfinished and marked topics (others are skipped) and tests the code examples.",
                  when="After “Apply”, or after a new topic map.", why="Completes the encyclopedia.",
                  cmd=lambda p: [PY, KNOW, "--all", _dom(p)]),
    "k_topic": dict(section="7", name="Rewrite one topic", duration="1–3 min", vpn=True, params=["domain", "topic"], stages="knowledge",
                   what="Rewrites the selected topic from the current state of the database (old page is replaced).",
                   when="When a page has an error, or books about exactly this topic were added.", why="Targeted refresh.",
                   cmd=lambda p: [PY, KNOW, "--topic", _dom(p), _topic(p, _dom(p)), "--force"]),
    "k_test_code": dict(section="7", name="Re-test code on all pages", duration="10–30 min", vpn=True, params=["domain"],
                  what="Runs every ```python example (in Docker if enabled); broken ones go to Qwen for a fix.",
                  when="After changing the Docker image or the test rules.", why="So the examples really work.",
                  cmd=lambda p: [PY, KNOW, "--test-code", _dom(p)]),
    "k_map": dict(section="7", name="New topic map (domain without encyclopedia)", duration="2–3 min", vpn=True, params=["domain", "count"],
                   confirm="This creates a NEW topic map. If the domain already has a map and pages, the old map is overwritten "
                           "(manual edits are lost). For a domain that already has an encyclopedia use “What do the new books add?”. Continue?",
                   what="Qwen builds the list of topics (table of contents) from the chapter titles of all books in the domain.",
                   when="Only for a domain that has no encyclopedia yet (AI, Linux, …).", why="First step of an encyclopedia.",
                   cmd=lambda p: [PY, KNOW, "--map", _dom(p), "--topics", str(_int(p, "count", 10, 300, 40)), "--force"]),
    # 6 – checks
    "l_all": dict(section="7", name="Encyclopedia → export + cards + Anki (one click)", duration="~20–40 s per page (first time), then only changed pages",
                  vpn=True, params=["domain"],
                  what="All three below: export file, Qwen writes cards for new/changed pages, builds the Anki package.",
                  when="After the encyclopedia of a domain is written or updated.", why="Everything ready for learning with one click.",
                  cmd=lambda p: [PY, LEARN, "--all", _dom(p)],
                  file_fn=lambda p: f"{DOCS.name}/{KNOWLEDGE.name}/{p.get('domain', '')}/_export/{p.get('domain', '')}_all.md"),
    "l_export": dict(section="7", name="Export the domain to one file", duration="seconds", params=["domain"],
                     what="All pages of the encyclopedia into _export\\: <domain>_knowledge.json, <domain>_knowledge.db (SQLite with "
                          "full-text search), <domain>_all.md (everything in one file) and the figures.",
                     when="After writing/updating the encyclopedia.", why="One clean knowledge base per domain for other tools.",
                     cmd=lambda p: [PY, LEARN, "--export", _dom(p)],
                     file_fn=lambda p: f"{DOCS.name}/{KNOWLEDGE.name}/{p.get('domain', '')}/_export/{p.get('domain', '')}_all.md"),
    "l_cards": dict(section="7", name="Encyclopedia → flash cards (Qwen)", duration="~20–40 s per page; unchanged pages are skipped", vpn=True,
                    params=["domain"],
                    what="Qwen writes ~12 cards per page: question/answer and fill-in-the-blank. Code cards use the REAL output of the example.",
                    when="After the encyclopedia changes. Only new or changed pages are redone.", why="Learning material from the merged knowledge.",
                    cmd=lambda p: [PY, LEARN, "--cards", _dom(p)]),
    "l_anki": dict(section="7", name="Build the Anki package", duration="seconds", params=["domain"],
                   what="Builds _export\\<domain>_cards.apkg – decks Knowledge::<domain>::<section>. Double-click to import into Anki.",
                   when="After making cards. Importing again updates the cards and keeps your review history.", why="Study in Anki (PC and phone).",
                   cmd=lambda p: [PY, LEARN, "--anki", _dom(p)]),
    "l_status": dict(section="7", name="Cards status", duration="seconds", params=["domain"],
                     what="How many pages have cards and which changed since.", when="Any time.", why="Overview.",
                     cmd=lambda p: [PY, LEARN, "--status", _dom(p)]),
    "d_next": dict(section="5", name="Distil the next book(s) → review", duration="~5–30 min per book", vpn=True,
                   params=["domain", "profile", "books"],
                   what="Reads only the next book(s) of the domain (newest first), merges what they teach into the knowledge base, "
                        "checks and links it, then writes a REVIEW (batch_latest.md): new items, what was added to existing items, "
                        "what was only confirmed, what the model doubts, questions to check in Jan. Then it STOPS and waits.",
                   when="The normal way to distil: one book (or a few) at a time, so you can judge the result before going on.",
                   why="You stay in control: nothing goes into the cards before you approve it.",
                   cmd=lambda p: [PY, DISTILL, "--run", _dom(p)] + _books(p) + _prof(p),
                   file_fn=lambda p: f"{DOCS.name}/_Destileria/{p.get('domain', '')}/batch_latest.md"),
    "d_mindmap": dict(section="5", name="Mind map of the distilled knowledge", duration="opens at once", params=["domain"],
                      open="/view/mindmap?domain={domain}",
                      what="The knowledge base as a radial mind map: domain → sections → topics → items; an item (e.g. ls) in the "
                           "center with its options around it, and from each option its answer, example and what other books added. "
                           "Click a branch to put it in the center, search by name, links lead to related items.",
                      when="Any time after a batch – to see what was distilled and how it hangs together.",
                      why="See the whole and the details at once; a good way to review a batch before approving it.",
                      cmd=lambda p: [PY, DISTILL, "--mindmap", _dom(p)]),
    "d_approve": dict(section="5", name="Approve the batch (go on)", duration="seconds", params=["domain"],
                      what="The reviewed batch is good: it is kept, the next batch can start, and its items go into the cards.",
                      when="After reading batch_latest.md and checking a few items in Jan.", why="Your decision.",
                      cmd=lambda p: [PY, DISTILL, "--approve", _dom(p)]),
    "d_undo": dict(section="5", name="Undo the batch", duration="seconds", params=["domain"],
                   confirm="Everything the last batch changed in the knowledge base is taken back (its books will be read again "
                           "next time). Continue?",
                   what="Takes the last batch back completely. Then change the profile or the rules (destileria_rules.md, "
                        "profiles\\<profile>.md) and run the batch again.",
                   when="When the review shows the batch is not good.", why="Try again with better rules – nothing is lost.",
                   cmd=lambda p: [PY, DISTILL, "--undo", _dom(p)]),
    "d_run": dict(section="5", name="Distil ALL remaining books (one big batch)", duration="hours – resumable; Stop any time", vpn=True,
                  confirm="Destileria reads EVERY part of every book of this domain with Qwen (many thousands of calls) and runs "
                          "the examples in Docker. It takes hours; you can stop it any time and it continues. Continue?",
                  what="1 extract items from every chunk (repeated text skipped) · 2 merge the same item from all books · 3 the model "
                       "checks them · 4 run examples in Docker and compare with --help (tech profile) · 5 coverage audit · 6 links "
                       "(what to learn first) · 7 pages in learning order + map · 8 Anki package. Profile: automatic by folder "
                       "name (Forex → trading) or choose one; it is remembered for the domain.",
                  when="Any time (does not need the RAG database).", why="Clear, exact, checked knowledge without repetition – for learning.",
                  params=["domain", "profile"],
                  cmd=lambda p: [PY, DISTILL, "--run", _dom(p)] + _prof(p),
                  file_fn=lambda p: f"{DOCS.name}/_Destileria/{p.get('domain', '')}/000_Index.md"),
    "d_try": dict(section="5", name="Try Destileria on a sample (200 chunks)", duration="20–60 min", vpn=True,
                  params=["domain", "profile"],
                  what="Reads only 200 chunks spread over all books of the domain, then merges, checks, links and writes the pages "
                       "and cards – to see what the profile produces before the full run. The full run later continues from here.",
                  when="Before the first full run of a domain, or after editing its profile.", why="See the result in minutes, not days.",
                  cmd=lambda p: [PY, DISTILL, "--run", _dom(p), "--sample", "200"] + _prof(p),
                  file_fn=lambda p: f"{DOCS.name}/_Destileria/{p.get('domain', '')}/000_Index.md"),
    "d_cards": dict(section="6", name="Anki cards from Destileria", duration="~1 min per 100 items (first time); then only new items", vpn=True,
                    params=["domain"],
                    what="Splits every distilled item into 1–4 small cards with one fact each (question → short answer, or fill in "
                         "the blank), adds \"what does this print?\" cards for tested examples, in the learning order (basics first), "
                         "and builds <domain>_destileria.apkg.",
                    when="After a Destileria run (the full run does this at its end too). Again after new books were distilled.",
                    why="Small cards are remembered, big ones are not. Re-importing keeps your Anki review history.",
                    cmd=lambda p: [PY, DISTILL, "--step", "cards", _dom(p)],
                    file_fn=lambda p: f"{DOCS.name}/_Destileria/{p.get('domain', '')}/cards_report.md"),
    "d_status": dict(section="5", name="Destileria status", duration="seconds", params=["domain"],
                     what="How many chunks are read, how many items, how many examples ran, audit coverage.", when="Any time.",
                     why="Overview.", cmd=lambda p: [PY, DISTILL, "--status", _dom(p)],
                     file_fn=lambda p: f"{DOCS.name}/_Destileria/{p.get('domain', '')}/review.md"),
    "d_image": dict(section="5", name="Build the bash test image (destileria-bash)", duration="3–10 min, once",
                    what="Ubuntu with the usual tools and sample files – bash/Linux examples are run in it.",
                    when="Once, before the first Destileria run.", why="Without it bash examples are not checked.",
                    cmd=lambda p: [PY, DISTILL, "--build-image"]),
    "chk_books": dict(section="8", name="Check: book converter", duration="seconds",
                       what="Python packages, Tesseract, Node.js/npx, RAG database, Qwen server.", when="When something does not work.",
                       why="Diagnosis.", cmd=lambda p: [PY, BOOKS, "--check"]),
    "chk_knowledge": dict(section="8", name="Check: Knowledge", duration="5–10 s",
                       what="RAG search, Qwen answers, language, output folder.", when="When something does not work.", why="Diagnosis.",
                       cmd=lambda p: [PY, KNOW, "--check"]),
    "docker_test": dict(section="8", name="Test Docker container", duration="5–10 s",
                        what="4 small examples through the container (the last one must report: no network).",
                        when="After building the image.", why="So code testing runs safely.",
                        cmd=lambda p: [PY, KNOW, "--docker-test"]),
    "rr_download": dict(section="8", name="Download the local reranker", duration="2–10 min (~0.6 GB, once)",
                        what="Downloads bge-reranker-v2-m3 (multilingual, int8) into Models\\. It re-orders every search in Jan by real "
                             "relevance on this computer – no LLM server, no VPN. Resumes if interrupted.",
                        when="Once. Then point RAG_RERANK_CMD in Jan at app\\rerank.py (GUIDE 14.1).",
                        why="Better first results for code and Serbian questions, also when the LLM server is off.",
                        cmd=lambda p: [PY, RERANK, "--download"]),
    "rr_test": dict(section="8", name="Test the reranker", duration="10–30 s",
                    what="Loads the local reranker, ranks 4 sample passages (English + Serbian) and shows the time per search; "
                         "also tries the LLM reranker.",
                    when="After the download, or when search in Jan feels slow.", why="Read-only – changes nothing.",
                    cmd=lambda p: [PY, RERANK, "--test"]),
    "search_tune": dict(section="8", name="Tune search: reranker & keyword weight", duration="1–3 h (first time; then minutes)", vpn=True,
                        confirm="Builds a small test database from 25 sample books (Reports\\embedding_test, the real RAG database is "
                                "not touched) and asks 120 questions with 3 keyword weights, with and without the rerankers. Continue?",
                        what="Measures which settings find the right passage most often for YOUR books: RAG_HYBRID_WEIGHT 0.6 / 0.8 / 1.0, "
                             "and the local vs LLM reranker (hit@5, MRR, seconds per search).",
                        when="Once after downloading the reranker. Put the winning values into Jan (GUIDE 14.1).",
                        why="Numbers instead of guessing.",
                        cmd=lambda p: [PY, BENCH, "--models", "e5-large", "--rerankers", "local,llm", "--weights", "0.6,0.8,1.0"],
                        file=f"{REPORTS.name}/embedding_benchmark.md"),
    "emb_test": dict(section="8", name="Compare embedding models (optional)", duration="several hours – run overnight", vpn=True,
                     confirm="OPTIONAL comparison only – the RAG database is already set to multilingual-e5-large. "
                             "This runs for hours and the first model it tests is the OLD small one (MiniLM), just as a baseline. Continue?",
                     what="Optional: compares the OLD small model (MiniLM, baseline), multilingual-e5-large (the one RAG_DB uses) "
                         "and bge-m3 on 25 sample books in test databases (Reports\\embedding_test), asks 120 Qwen-written questions in English and Serbian, with and without "
                         "re-ranking, and measures hit@5 / MRR and chunks per second. The real RAG database is not touched.",
                     when="Only if you want numbers on model quality. Not needed for building RAG_DB.", why="Numbers instead of guessing.",
                     cmd=lambda p: [PY, BENCH, "--dml"], file=f"{REPORTS.name}/embedding_benchmark.md"),
    "hw_check": dict(section="8", name="What can this computer run? (hardware check)", duration="10–30 s",
                     what="Looks at the CPU, RAM, graphics card(s) and their memory, disk and Python, then says for every optional "
                          "feature – GPU embedding, the Docling PDF engine, the local reranker, quality measurement, a local "
                          "backup LLM – ✅ runs well · 🟡 possible but slow · ❌ not here · 🟢 already on, and how to turn it on.",
                     when="On every new computer, and after a new graphics card or driver.",
                     why="Use what the machine can do, without guessing. Read-only.",
                     cmd=lambda p: [PY, HW], file=f"{REPORTS.name}/hardware.md"),
    "docling_install": dict(section="8", name="Install the Docling PDF engine (tables, better OCR)", duration="5–20 min (~3 GB, once)",
                            confirm="Installs PyTorch (with CUDA on an NVIDIA card) and Docling with pip – about 3 GB. Only runs if the "
                                    "hardware check says this computer can run it. Continue?",
                            what="Docling (IBM, MIT licence) reads PDF layout, rebuilds tables and OCRs scans with its own models; "
                                 "on an NVIDIA card it is fast. Your books stay as they are – you choose per book or for all new books.",
                            when="Once, on a computer where the hardware check shows ✅ for Docling.",
                            why="Tables and scanned pages come out much better than with PyMuPDF + Tesseract.",
                            cmd=lambda p: [PY, HW, "--install", "docling"]),
    "eval_run": dict(section="8", name="Measure search & answer quality", duration="20–60 min the first time; later 10–30 min", vpn=True,
                     what="A fixed set of test questions written from YOUR books (made once, then always the same): does the search "
                          "find the right passage (hit@1, hit@5, MRR), is the page found, and are Qwen's answers built only on the "
                          "found text – or does it say 'not in the books'. Every run is compared with the previous one.",
                     when="Before and after every change: new reranker, other keyword weight, re-converted books, a new database.",
                     why="Numbers instead of a feeling – you see at once whether a change helped or hurt.",
                     cmd=lambda p: [PY, EVAL], file=f"{REPORTS.name}/eval_report.md"),
    "move_prepare": dict(section="8", name="Prepare for moving to another computer", duration="1–2 min",
                         what="Counts every folder, notes where the MCP folder is and reads the RAG database, then writes "
                              "MOVE_INFO.json and Reports\\move_prepare.md: the exact copy command for the USB stick, how big it "
                              "must be, and what to install on the new computer. Changes nothing.",
                         when="On the OLD computer, right before copying.",
                         why="So the new computer can check that everything arrived, and nothing has to be redone.",
                         cmd=lambda p: [PY, MOVE, "--prepare"], file=f"{REPORTS.name}/move_prepare.md"),
    "move_check": dict(section="8", name="Check this computer after moving", duration="1–2 min",
                       what="Python and packages, Node.js, Tesseract, NVIDIA GPU, every folder (compared with the old computer), "
                            "the search model, and whether the RAG database points into THIS folder. Ends with a short to-do list.",
                       when="On the NEW computer, after install.ps1.", why="Read-only – changes nothing.",
                       cmd=lambda p: [PY, MOVE, "--check"], file=f"{REPORTS.name}/move_check.md"),
    "move_fix": dict(section="8", name="Fix paths after moving", duration="seconds to a minute",
                     confirm="Rewrites the book paths stored in the RAG database (and in the Destileria / Knowledge state "
                             "files) from the old folder to this one. Nothing is re-embedded or deleted; it can be undone "
                             "(Undo path fix). Close Jan first. Continue?",
                     what="Only needed when the MCP folder is at a DIFFERENT path than on the old computer. The RAG database "
                          "stores the full path of every book; this changes only those paths – seconds instead of days of rebuilding.",
                     when="When 'Check this computer after moving' says so.",
                     why="Without it every book looks new to 'Build the RAG database'.",
                     cmd=lambda p: [PY, MOVE, "--fix-paths"]),
    "jan_config": dict(section="8", name="Make Jan MCP settings for this computer", duration="seconds",
                       what="Builds Jan's MCP server list for THIS computer: your servers from the old computer (saved by 'Prepare "
                            "for moving', keys never copied) plus books, knowledge, local-rag and filesystem with this computer's "
                            "Python, Node.js and folder paths and your search settings. Writes Reports\\jan_mcp_config.json – Jan is not touched.",
                       when="On the new computer after install.ps1, or whenever Jan's servers stay red.",
                       why="No typing of paths into Jan by hand.",
                       cmd=lambda p: [PY, MOVE, "--jan-config"], file=f"{REPORTS.name}/jan_mcp_config.json"),
    "jan_write": dict(section="8", name="Write the Jan MCP settings", duration="seconds",
                      confirm="Close Jan first. Writes the settings from 'Make Jan MCP settings' into Jan "
                              "(%APPDATA%\\Jan\\data\\mcp_config.json). The current file is kept next to it as "
                              "mcp_config.before_localrag_<date>.json. Continue?",
                      what="Puts the new server list into Jan. Keys (e.g. Serper) are not copied – enter them in Jan; the LLM key "
                           "comes from setx JAN_API_KEY.",
                      when="After 'Make Jan MCP settings for this computer', with Jan closed.",
                      why="Jan starts with every server pointing to the right place.",
                      cmd=lambda p: [PY, MOVE, "--jan-write"]),
    "move_undo": dict(section="8", name="Undo path fix", duration="seconds",
                      confirm="Puts the RAG database and the state files back as they were before the last path fix. Continue?",
                      what="Restores the previous version of the RAG database and the backed-up state files (Logs\\move_backup).",
                      when="Only if the path fix went wrong.", why="Every change can be taken back.",
                      cmd=lambda p: [PY, MOVE, "--undo-paths"]),
    "docker_build": dict(section="8", name="Build / rebuild Docker image", duration="3–15 min",
                         what="docker build -t knowledge-code docker_code (packages for code testing).",
                         when="First time, or when the Dockerfile changes.", why="Without the image, code tests cannot run in a container.",
                         cmd=lambda p: ["docker", "build", "-t", "knowledge-code", str(APP / "docker_code")]),
}

# ---------------------------------------------------------------------------
#  Job runner (one at a time – two jobs must not write to the RAG database at once)
# ---------------------------------------------------------------------------
class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.info = None
        self.lines = []
        self.partial = ""

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, aid: str, params: dict) -> str:
        a = ACTIONS[aid]
        cmd = a["cmd"](params)
        with self.lock:
            if self.running():
                raise RuntimeError("Another job is running – wait for it or stop it.")
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            jid = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + aid
            env = dict(os.environ)
            env.update({k: v for k, v in load_settings().items() if v != ""})
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUNBUFFERED"] = "1"
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            self.proc = subprocess.Popen(cmd, cwd=MCP, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, creationflags=flags)
            name = a["name"] + (f" · {params.get('domain')}" if params.get("domain") else "") + \
                (f" · {params.get('topic')}" if params.get("topic") else "")
            shown = " ".join(Path(c).name if c.endswith(".py") else c for c in cmd[1:]) if cmd[0] == PY else " ".join(cmd)
            self.info = {"id": jid, "action": aid, "name": name, "command": shown, "stages": a.get("stages", ""),
                         "start": datetime.now().isoformat(timespec="seconds"), "log": f"{jid}.txt"}
            self.lines, self.partial = [], ""
            threading.Thread(target=self._reader, args=(self.proc, self.info), daemon=True).start()
            return jid

    def _reader(self, proc, info):
        logf = open(LOG_DIR / info["log"], "w", encoding="utf-8")
        logf.write(f"# {info['name']}\n# {info['command']}\n# started: {info['start']}\n\n")
        buf = b""
        while True:
            ch = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(1)
            if not ch:
                break
            buf += ch
            try:
                txt = buf.decode("utf-8")
                buf = b""
            except UnicodeDecodeError:
                continue
            self._feed(txt, logf)
        proc.wait()
        if self.partial:
            self._commit_line(self.partial, logf)
            self.partial = ""
        end = datetime.now()
        info.update({"end": end.isoformat(timespec="seconds"), "exit_code": proc.returncode,
                     "duration_s": round((end - datetime.fromisoformat(info["start"])).total_seconds())})
        info["result"] = "stopped" if info.get("stopped") else ("ok" if proc.returncode == 0 else "failed")
        logf.write(f"\n# finished: {info['end']} · exit code {proc.returncode} · {info['result']}\n")
        logf.close()
        with open(HIST, "a", encoding="utf-8") as f:
            f.write(json.dumps(info, ensure_ascii=False) + "\n")

    def _commit_line(self, line, logf):
        self.lines.append(line)
        logf.write(line + "\n")
        logf.flush()

    def _feed(self, txt, logf):
        txt = txt.replace("\r\n", "\n")
        for i, part in enumerate(txt.split("\n")):
            if i > 0:
                self._commit_line(self.partial, logf)
                self.partial = ""
            if "\r" in part:                      # progress line that overwrites itself
                self.partial = part.split("\r")[-1]
            else:
                self.partial += part

    def stop(self):
        if not self.running():
            return False
        self.info["stopped"] = True
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)
        else:
            self.proc.terminate()
        return True

    def state(self, since: int):
        return {"running": self.running(), "info": self.info, "since": since,
                "lines": self.lines[since:], "total": len(self.lines), "current": self.partial}


JOB = Job()

# ---------------------------------------------------------------------------
#  Status (top of the page + recommended next steps)
# ---------------------------------------------------------------------------
_cache = {"t": 0, "data": None}
_cache_lock = threading.Lock()


def _qwen_ok(url: str):
    base = url.split("/chat/completions")[0]
    try:
        with urllib.request.urlopen(base + "/models", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def _docker_state():
    try:
        r = subprocess.run(["docker", "image", "inspect", "knowledge-code"], capture_output=True, timeout=8)
        if r.returncode != 0:
            # the image built before the English rename is called znanje-kod: give it the new name (nothing is rebuilt)
            old = subprocess.run(["docker", "image", "inspect", "znanje-kod"], capture_output=True, timeout=8)
            if old.returncode == 0:
                subprocess.run(["docker", "tag", "znanje-kod", "knowledge-code"], capture_output=True, timeout=15)
                r = subprocess.run(["docker", "image", "inspect", "knowledge-code"], capture_output=True, timeout=8)
        if r.returncode == 0:
            return "ok"
        info = subprocess.run(["docker", "info"], capture_output=True, timeout=10)
        return "no image" if info.returncode == 0 else "not running"
    except FileNotFoundError:
        return "not installed"
    except Exception:
        return "not running"


def compute_status() -> dict:
    s = load_settings()
    md_names, cleaned, total = {}, 0, 0
    per_domain_books = {}
    for p in DOCS.rglob("*.md") if DOCS.exists() else []:
        if p.parts and ({"_Knowledge", "_Znanje"} & set(p.parts)) or p.name.startswith("_"):
            continue
        total += 1
        parts = p.relative_to(DOCS).parts
        dom = parts[0] if len(parts) > 1 else ""
        per_domain_books[dom] = per_domain_books.get(dom, 0) + 1
        md_names[re.sub(r"[^a-z0-9]", "", p.stem.lower())] = p
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                if re.search(r"<!-- (cleaned|sredjeno):", f.read(800)):
                    cleaned += 1
        except Exception:
            pass
    waiting = done_in_input = None
    try:                                   # same logic as the converter (--pending)
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run([PY, BOOKS, "--pending"], cwd=MCP, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=90)
        m = re.search(r"Total in[^:]*:\s*(\d+)\s*·\s*already done:\s*(\d+)\s*·\s*waiting:\s*(\d+)", r.stdout)
        if m:
            done_in_input, waiting = int(m.group(2)), int(m.group(3))
    except Exception:
        pass
    if waiting is None:                    # fallback: rough file-name match
        inp = [p for p in INPUT.rglob("*") if p.is_file() and p.suffix.lower() in BOOK_EXT] if INPUT.exists() else []
        waiting = sum(1 for p in inp if re.sub(r"[^a-z0-9]", "", p.stem.lower()) not in md_names)
        done_in_input = len(inp) - waiting

    rows = []
    for o in domains():
        row = {"domain": o, "books": per_domain_books.get(o, 0), "has_map": False}
        mp = KNOWLEDGE / o / "_topic_map.json"
        if mp.exists():
            try:
                d = json.loads(mp.read_text(encoding="utf-8"))
                sp = KNOWLEDGE / o / "_state.json"
                st = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
            except Exception:
                d, st = {}, {}
            ids = [t["id"] for sx in d.get("sections", []) for t in sx.get("topics", [])]
            files = {p.name for p in (DOCS / o).rglob("*.md") if not ({"_Knowledge", "_Znanje"} & set(p.parts)) and not p.name.startswith("_")}
            code_bad = 0
            for i in ids:
                mm = re.search(r"(\d+) fail", str(st.get(i, {}).get("code", "")))
                code_bad += int(mm.group(1)) if mm else 0
            row.update({"has_map": True, "topic": len(ids),
                        "done": sum(1 for i in ids if st.get(i, {}).get("status") == "ok"),
                        "error": sum(1 for i in ids if st.get(i, {}).get("status") == "error"),
                        "refresh": sum(1 for i in ids if st.get(i, {}).get("status") == "refresh"),
                        "new_books": len(files - set(d.get("books", []))) if d.get("books") else 0,
                        "code_failures": code_bad})
        rows.append(row)

    qwen = _qwen_ok(s["JAN_API_URL"])
    docker = _docker_state() if s.get("KNOWLEDGE_CODE_DOCKER") == "1" else "off"
    disk_gb = round(shutil.disk_usage(MCP).free / 1e9, 1)

    dup_open = 0
    try:
        dup_open = sum(1 for it in json.loads(DUP_PLAN.read_text(encoding="utf-8"))
                       if (DOCS / it["drop"]).exists())
    except Exception:
        pass

    rec = []
    if disk_gb < 25:
        rec.append(("!", f"Only {disk_gb} GB free on the disk. Conversion and the RAG database grow – free up at least 30 GB before larger jobs.", ""))
    if waiting:
        rec.append(("1", f"{waiting} books are waiting in Input_Books → “Convert new books”.", "convert"))
    if done_in_input:
        rec.append(("1", f"{done_in_input} books are converted but the originals are still in Input_Books → “Move finished books”.", "move_done"))
    if dup_open:
        rec.append(("2", f"The duplicates plan has {dup_open} copies still in Documents → “Review duplicates side by side”, then “Apply”.", "dup_review"))
    if total - cleaned > 0 and not waiting:
        rec.append(("3", f"{total - cleaned} Markdown files are not cleaned with the latest rules → “Clean up existing Markdown”.", "clean"))
    for z in rows:
        dd = DOCS / "_Destileria" / z["domain"]
        items_f, apkg_d = dd / "items.json", dd / f"{z['domain']}_destileria.apkg"
        if z["books"] >= 5 and not items_f.exists():
            rec.append(("5", f"{z['domain']}: {z['books']} books, not distilled yet → “Try Destileria on a sample”, then the full run.", "d_try"))
        elif items_f.exists() and (not apkg_d.exists() or items_f.stat().st_mtime > apkg_d.stat().st_mtime + 60):
            rec.append(("6", f"{z['domain']}: Destileria has new or changed items → “Anki cards from Destileria”.", "d_cards"))
        if z["has_map"] and z.get("new_books"):
            rec.append(("7", f"{z['domain']}: {z['new_books']} new books since the encyclopedia was made → “Update encyclopedia”.", "k_update"))
        if z["has_map"] and z["topic"] - z["done"] > 0:
            rec.append(("7", f"{z['domain']}: {z['topic'] - z['done']} topics not written yet → “Write missing topics”.", "k_all"))
        if z.get("has_map") and z.get("done") and z.get("topic") == z.get("done"):
            apkg = KNOWLEDGE / z["domain"] / "_export" / f"{z['domain']}_cards.apkg"
            pages = list((KNOWLEDGE / z["domain"]).glob("[0-9][0-9][0-9]_*.md"))
            if not apkg.exists() or any(p.stat().st_mtime > apkg.stat().st_mtime for p in pages):
                rec.append(("7", f"{z['domain']}: encyclopedia is complete – "
                            + ("cards/export are older than the pages" if apkg.exists() else "no Anki cards yet")
                            + " → “Export + cards + Anki”.", "l_all"))
    if not [x for x in rec if x[0] != "!"]:
        rec.append(("✓", "Everything is up to date. Next: add new books, or distil a domain with Destileria (step 5) and make its cards (step 6).", ""))
    return {"time": datetime.now().strftime("%H:%M:%S"), "waiting": waiting, "done_in_input": done_in_input,
            "md_total": total, "md_cleaned": cleaned, "disk_gb": disk_gb, "knowledge": rows, "qwen": qwen,
            "docker": docker, "next_steps": [{"step": k, "text": t, "action": a} for k, t, a in rec], "settings": s}


def status(force=False):
    with _cache_lock:
        if force or not _cache["data"] or time.time() - _cache["t"] > 60:
            _cache["data"] = compute_status()
            _cache["t"] = time.time()
        return _cache["data"]


def history(n=60):
    if not HIST.exists():
        return []
    rows = [json.loads(l) for l in HIST.read_text(encoding="utf-8").splitlines() if l.strip()]
    return rows[-n:][::-1]


def safe_file(rel: str):
    p = (MCP / rel).resolve()
    if MCP not in p.parents or p.suffix.lower() not in (".md", ".txt", ".json", ".log") or not p.exists():
        return None
    return p


# ---------------------------------------------------------------------------
#  Duplicate review (side-by-side)
# ---------------------------------------------------------------------------
def _doc(rel: str):
    p = (DOCS / rel).resolve()
    if DOCS.resolve() not in p.parents or p.suffix.lower() != ".md":
        return None
    return p


def dup_list() -> dict:
    try:
        plan = json.loads(DUP_PLAN.read_text(encoding="utf-8"))
    except Exception:
        plan = []
    try:
        check = json.loads(DUP_CHECK.read_text(encoding="utf-8"))
    except Exception:
        check = []
    for it in plan:
        it["exists"] = bool(_doc(it["drop"]) and _doc(it["drop"]).exists())
        it["keep_exists"] = bool(_doc(it["keep"]) and _doc(it["keep"]).exists())
        it.setdefault("approved", it.get("kind") in ("duplicate", "duplikat"))
    in_plan = {frozenset((it["drop"], it["keep"])) for it in plan}
    check = [c for c in check if frozenset((c["a"], c["b"])) not in in_plan
             and _doc(c["a"]) and _doc(c["a"]).exists() and _doc(c["b"]) and _doc(c["b"]).exists()]
    return {"plan": plan, "check": check}


def _body(t: str) -> str:
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    t = re.sub(r"^---\n.*?\n---\n", "", t, flags=re.S)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def book_info(rel: str) -> dict:
    p = _doc(rel)
    if not p or not p.exists():
        return {"rel": rel, "exists": False}
    t = p.read_text(encoding="utf-8", errors="replace")
    body = _body(t)
    name = re.sub(r"[._]", " ", p.stem)
    years = re.findall(r"(?:©|\(c\)|copyright)[^\n]{0,40}?((?:19|20)\d\d)", t[:80000], re.I)
    ed = re.findall(r"\b(first|second|third|fourth|fifth|sixth|seventh|1st|2nd|3rd|4th|5th|6th|7th)\s+edition", t[:80000], re.I)
    heads = [l.lstrip("# ").strip() for l in t.splitlines() if re.match(r"#{1,3} \S", l)][:25]
    mid = len(body) // 2
    return {"rel": rel, "exists": True, "folder": str(p.parent.relative_to(DOCS)), "file_name": p.name,
            "mb": round(len(t.encode("utf-8")) / 1e6, 2), "words": len(re.findall(r"\w+", body)),
            "code_blocks": t.count("```") // 2, "year": max(years) if years else (max(re.findall(r"(?:19|20)\d\d", name) or ["?"])),
            "edition": ed[0].lower() if ed else "?", "headings": heads,
            "start": body[:3500], "middle": body[mid:mid + 2000]}


def dup_save(items: list) -> int:
    clean = []
    for it in items:
        a, b = str(it.get("drop", "")), str(it.get("keep", ""))
        if not _doc(a) or not _doc(b) or a == b:
            continue
        clean.append({"drop": a, "keep": b, "similarity": it.get("similarity", 0),
                      "kind": it.get("kind", "manual"), "approved": bool(it.get("approved"))})
    REPORTS.mkdir(exist_ok=True)
    DUP_PLAN.write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")
    return sum(1 for c in clean if c["approved"])


# ---------------------------------------------------------------------------
#  HTTP
# ---------------------------------------------------------------------------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body if isinstance(body, bytes) else (json.dumps(body, ensure_ascii=False) if not isinstance(body, str) else body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def _local_only(self) -> bool:
        """Blocks other websites (CSRF) and DNS rebinding: Host must be this computer, Origin (if sent) too."""
        host = (self.headers.get("Host") or "").lower()
        if host not in {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}:
            self._send(403, {"error": "forbidden host"})
            return False
        origin = self.headers.get("Origin")
        if origin and origin.lower() not in {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}:
            self._send(403, {"error": "forbidden origin"})
            return False
        return True

    def do_GET(self):
        if not self._local_only():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if u.path == "/api/meta":
            acts = {k: {kk: vv for kk, vv in a.items() if kk not in ("cmd", "file_fn")} | {"has_file": bool(a.get("file") or a.get("file_fn"))}
                    for k, a in ACTIONS.items()}
            return self._send(200, {"sections": SECTIONS, "actions": acts, "domains": domains(), "profiles": profiles(), "hw": hw_options(),
                                    "mcp": str(MCP)})
        if u.path == "/api/status":
            return self._send(200, status(q.get("refresh") == "1"))
        if u.path == "/api/topics":
            return self._send(200, topics(q.get("domain", "")))
        if u.path == "/api/job":
            return self._send(200, JOB.state(int(q.get("since", 0))))
        if u.path == "/api/history":
            return self._send(200, history())
        if u.path == "/api/dup":
            return self._send(200, dup_list())
        if u.path == "/api/books":
            return self._send(200, book_info(q.get("rel", "")))
        if u.path == "/api/log":
            p = LOG_DIR / Path(q.get("id", "")).name
            return self._send(200, p.read_text(encoding="utf-8", errors="replace") if p.exists() else "no log", "text/plain; charset=utf-8")
        if u.path == "/view/mindmap":
            dom = q.get("domain", "")
            f = None
            if dom in domains() or (DOCS / "_Destileria" / dom).is_dir() and re.fullmatch(r"[A-Za-z0-9 _-]+", dom or ""):
                cand = (DOCS / "_Destileria" / dom / "mindmap.html").resolve()
                f = cand if cand.is_file() and DOCS.resolve() in cand.parents else None
            if not f:
                return self._send(404, f"No mind map for '{dom}' yet – run Destileria for it (step 5).", "text/plain; charset=utf-8")
            return self._send(200, f.read_text(encoding="utf-8"), "text/html; charset=utf-8")
        if u.path == "/api/file":
            rel = q.get("path", "")
            a = ACTIONS.get(q.get("action", ""))
            if a:
                rel = a.get("file") or (a["file_fn"](q) if a.get("file_fn") else "")
            p = safe_file(rel)
            return self._send(200, p.read_text(encoding="utf-8", errors="replace")[:400000] if p else f"File does not exist (yet): {rel}",
                              "text/plain; charset=utf-8")
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._local_only():
            return
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._send(415, {"error": "JSON only"})
        n = int(self.headers.get("Content-Length", 0) or 0)
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            data = {}
        u = urlparse(self.path)
        try:
            if u.path == "/api/run":
                aid = data.get("action")
                if aid not in ACTIONS or "cmd" not in ACTIONS[aid]:
                    raise ValueError("unknown action")
                return self._send(200, {"ok": True, "id": JOB.start(aid, data.get("params", {}))})
            if u.path == "/api/stop":
                return self._send(200, {"ok": JOB.stop()})
            if u.path == "/api/dup":
                if JOB.running() and JOB.info and JOB.info.get("action", "").startswith("dup"):
                    raise RuntimeError("A duplicates job is running – wait for it to finish.")
                return self._send(200, {"ok": True, "approved": dup_save(data.get("plan", []))})
            if u.path == "/api/settings":
                save_settings(data)
                status(True)
                return self._send(200, {"ok": True})
        except Exception as e:
            return self._send(400, {"ok": False, "error": str(e)})
        return self._send(404, {"error": "not found"})


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>LocalRAG</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#f5f6f8;--card:#fff;--ink:#000;--mut:#000;--line:#b8bec9;--acc:#1747b8;--ok:#16a34a;--warn:#f59e0b;--err:#dc2626;--off:#9aa3b2}
*{box-sizing:border-box}body{margin:0;font:500 14.5px/1.45 system-ui,Segoe UI,Roboto,sans-serif;-webkit-font-smoothing:antialiased;background:var(--bg);color:var(--ink)}
header{background:#1d2330;color:#fff;padding:10px 18px;display:flex;align-items:center;gap:16px;position:sticky;top:0;z-index:5}
header h1{font-size:17px;margin:0;font-weight:600}header .sp{flex:1}
header button{background:#344054;color:#fff;border:0;border-radius:6px;padding:6px 10px;cursor:pointer}
.wrap{display:grid;grid-template-columns:minmax(480px,1.1fr) minmax(420px,1fr);gap:14px;padding:14px}
.col{display:flex;flex-direction:column;gap:12px;min-width:0}
.wrap>.col:last-child{position:sticky;top:60px;align-self:start}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.card h2{font-size:15px;margin:0 0 10px;display:flex;align-items:center;gap:8px}
.card h2 .n{display:inline-block;width:22px;height:22px;border-radius:50%;background:var(--acc);color:#fff;text-align:center;font-size:13px;line-height:22px}
.sub{color:var(--mut);margin:-4px 0 10px;font-size:13px}
.dot{display:inline-block;width:12px;height:12px;border-radius:50%;vertical-align:middle;flex:none}
.g{background:var(--ok)}.y{background:var(--warn)}.r{background:var(--err)}.o{background:var(--off)}
.sys{display:grid;grid-template-columns:repeat(6,1fr);gap:8px}
.tile{border:1px solid var(--line);border-radius:8px;padding:8px 10px}
.tile .v{font-size:19px;font-weight:700;display:flex;align-items:center;gap:8px}.tile .l{color:var(--mut);font-size:13px}
table.dom{width:100%;border-collapse:collapse;font-size:13.5px}
table.dom th{color:#000;font-weight:700;font-size:13px;text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)}
table.dom td{padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:middle}
table.dom .c{text-align:center}table.dom tr:last-child td{border-bottom:0}
.legend{display:flex;gap:14px;color:var(--mut);font-size:13px;margin-top:8px;flex-wrap:wrap}.legend span{display:flex;align-items:center;gap:5px}
.rec{display:flex;gap:10px;align-items:center;padding:7px 10px;border-radius:8px;background:#eef4ff;margin-top:6px}
.rec.warn{background:#fdecec}.rec .k{font-weight:700;color:var(--acc);min-width:16px;text-align:center}.rec.warn .k{color:var(--err)}.rec .t{flex:1}
.act{border-top:1px solid var(--line);padding:10px 0;display:grid;grid-template-columns:1fr auto;gap:4px 12px;align-items:start}
.act:first-of-type{border-top:0;padding-top:2px}.act .nm{font-weight:600}
.act .ds{grid-column:1/2;color:var(--mut);font-size:13px}.act .ds b{color:#000;font-weight:700}
.act .bt{grid-row:1/3;grid-column:2;display:flex;flex-direction:column;gap:4px;align-items:flex-end}
.act .pr{grid-column:1/3;display:flex;gap:6px;flex-wrap:wrap;align-items:center}
button.run{background:var(--acc);color:#fff;border:0;border-radius:6px;padding:6px 14px;cursor:pointer;font-weight:600}
button.run:disabled{background:#6b7280;cursor:not-allowed}button.sec{background:#fff;color:var(--acc);border:1px solid var(--acc)}
button.lnk{background:none;border:0;color:var(--acc);cursor:pointer;padding:0;font-size:13px}
select,input{border:1px solid var(--line);border-radius:6px;padding:4px 6px;font:inherit;background:#fff}
.vpn{font-size:13px;color:#8a3300;font-weight:600;border:1px solid #fcd9b6;border-radius:4px;padding:0 4px;margin-left:6px}
/* pipeline */
.pipe{display:flex;gap:6px;margin:4px 0 10px;flex-wrap:wrap}
.stg{flex:1;min-width:90px;border:1px solid var(--line);border-radius:8px;padding:7px 8px;font-size:13px;text-align:center;background:#fafbfc;color:var(--mut)}
.stg b{display:block;font-size:13px;color:#000}.stg.done{background:#e8f7ee;border-color:#b7e4c7}.stg.done b{color:var(--ok)}
.stg.now{background:#eef4ff;border-color:var(--acc);box-shadow:0 0 0 2px #dbe7ff}.stg.now b{color:var(--acc)}
.stg.skip{background:#f2f4f7;border-style:dashed}.stg.skip b{color:#222}.stg i{display:block;font-style:normal;font-size:13px;color:#8a3300;margin-top:2px}
.bar{height:6px;background:#eef0f3;border-radius:99px;overflow:hidden;margin-bottom:8px}.bar i{display:block;height:100%;background:var(--acc);width:0}
.cnt{font-size:13px;color:var(--mut);margin-bottom:4px}
#log{background:#0f1420;color:#fff;font:13.5px/1.45 Consolas,ui-monospace,monospace;border-radius:8px;padding:10px;height:40vh;overflow:auto;white-space:pre-wrap;word-break:break-word}
#cur{color:#cfe0ff}.jobh{display:flex;gap:8px;align-items:center;margin-bottom:8px}.jobh .t{flex:1;font-weight:600}
button.stop{background:var(--err);color:#fff;border:0;border-radius:6px;padding:5px 10px;cursor:pointer}
table.h{width:100%;border-collapse:collapse;font-size:13px}table.h td,table.h th{padding:5px 6px;border-top:1px solid var(--line);text-align:left}
table.h th{color:var(--mut);font-weight:600;border-top:0}
.modal{position:fixed;inset:0;background:#0008;display:none;align-items:center;justify-content:center;z-index:9}
.modal .box{background:#fff;border-radius:10px;width:min(1000px,92vw);height:84vh;display:flex;flex-direction:column}
.modal .hd{padding:10px 14px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:10px}.modal .hd b{flex:1}
.modal pre{margin:0;padding:12px 14px;overflow:auto;flex:1;font:12.5px/1.45 Consolas,monospace;white-space:pre-wrap}
.set label{display:block;font-size:13px;color:var(--mut);margin-top:8px}.set input,.set select{width:100%}
nav.steps{display:flex;gap:6px;flex-wrap:wrap}
nav.steps button{background:#fff;border:1px solid var(--line);border-radius:99px;padding:4px 10px;cursor:pointer;font-size:13px}
/* duplicates review */
#dupm .box{width:min(1400px,96vw);height:92vh}
.dbody{flex:1;overflow:auto;padding:10px 14px}
table.dp{width:100%;border-collapse:collapse;font-size:13px}table.dp td,table.dp th{padding:6px;border-bottom:1px solid var(--line);vertical-align:top}
table.dp th{color:var(--mut);font-weight:600;text-align:left;font-size:13px}table.dp tr.done td{color:#000!important;text-decoration:line-through}
button.mini{background:#fff;color:var(--acc);border:1px solid var(--acc);border-radius:5px;padding:2px 8px;font-size:13px;cursor:pointer;margin:1px 2px}
button.mini:hover,button.sec:hover{background:#eef4ff}.intro{margin:0 0 8px;font-size:13px;color:#000}
.note{margin:0 0 10px;padding:10px 12px;border-radius:8px;background:#fff7e6;border:1px solid #f5c26b;color:#4a2c00;font-size:13px}
.dbar button{white-space:nowrap}
.pill{display:inline-block;border-radius:99px;padding:1px 8px;font-size:13px;font-weight:600}
.pill.pg{background:#e7f6ee;color:var(--ok)}.pill.py{background:#fef3c7;color:#5c2a00}.pill.pred{background:#fdecec;color:var(--err)}
.cmp{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.bk{border:1px solid var(--line);border-radius:8px;padding:10px;min-width:0}.bk.keep{border-color:#86d3a5;background:#f6fcf8}.bk.drop{border-color:#f5b4b4;background:#fffafa}
.bk h3{margin:0 0 6px;font-size:13.5px;word-break:break-all}.bk .meta{font-size:13px;color:var(--mut);margin-bottom:6px}
.bk pre{white-space:pre-wrap;font:12px/1.4 Consolas,monospace;background:#fff;border:1px solid var(--line);border-radius:6px;padding:8px;max-height:30vh;overflow:auto;margin:4px 0 8px}
.bk ul{margin:4px 0 8px 16px;padding:0;font-size:13px;max-height:14vh;overflow:auto}
.dbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:10px 14px;border-top:1px solid var(--line);background:#fafbfc}
@media(max-width:1050px){.wrap{grid-template-columns:1fr}.wrap>.col:last-child{position:static}.sys{grid-template-columns:repeat(2,1fr)}.cmp{grid-template-columns:1fr}}
</style></head><body>
<header><h1>📚 LocalRAG</h1><span id="hdr" style="font-size:13px;color:#fff"></span><span class="sp"></span>
<span id="upd" style="font-size:13px;color:#fff"></span>
<button onclick="refresh(1)">↻ Refresh</button><button onclick="openSet()">⚙ Settings</button></header>
<div class="wrap">
 <div class="col">
  <div class="card"><h2>System</h2><div class="sys" id="sys"></div></div>
  <div class="card"><h2>Knowledge base by domain</h2>
   <table class="dom" id="dom"></table>
   <div class="legend"><span><i class="dot g"></i>OK / complete</span><span><i class="dot y"></i>needs attention</span>
    <span><i class="dot r"></i>missing / error</span><span><i class="dot o"></i>not applicable</span></div>
  </div>
  <div class="card"><h2>Next steps</h2><div id="recs"></div></div>
  <nav class="steps" id="nav"></nav>
  <div id="sections" class="col"></div>
 </div>
 <div class="col">
  <div class="card"><div class="jobh"><span class="t" id="jt">No job running</span><button class="stop" id="stopb" style="display:none" onclick="stopJob()">■ Stop</button></div>
   <div id="pipebox" style="display:none"><div class="cnt" id="cnt"></div><div class="bar"><i id="barfill"></i></div><div class="pipe" id="pipe"></div></div>
   <div id="log"><span style="color:#e6e9ef">Live output of the running job appears here. Every job is saved in the history below.</span></div></div>
  <div class="card"><h2>Job history</h2><div style="max-height:34vh;overflow:auto"><table class="h" id="hist"></table></div></div>
 </div>
</div>
<div class="modal" id="mod" onclick="if(event.target==this)closeM()"><div class="box"><div class="hd"><b id="mt"></b><button class="lnk" onclick="closeM()">Close ✕</button></div><pre id="mb"></pre></div></div>
<div class="modal" id="dupm"><div class="box"><div class="hd"><b id="dupt">Review duplicates</b>
  <button class="lnk" id="dupback" style="display:none" onclick="dupListView()">← back to list</button><button class="lnk" onclick="dupClose()">Close ✕</button></div>
 <div class="dbody" id="dupbody"></div>
 <div class="dbar" id="dupbar"></div></div></div>
<div class="modal" id="setm" onclick="if(event.target==this)this.style.display='none'"><div class="box" style="height:auto;width:min(560px,92vw)"><div class="hd"><b>Settings (apply to jobs started from the panel)</b></div>
 <div class="set" style="padding:12px 14px">
  <label>Qwen server (JAN_API_URL)</label><input id="s_url">
  <label>Model (JAN_MODEL)</label><input id="s_model">
  <label>Run code tests in a Docker container (KNOWLEDGE_CODE_DOCKER)</label><select id="s_dock"><option value="1">on</option><option value="0">off</option></select>
  <label>RAG database folder (RAG_DB_PATH) – empty = MCP\RAG_DB</label><input id="s_db" placeholder="(default: MCP\RAG_DB)">
  <label>Embedding model (RAG_MODEL_NAME) – empty = Xenova/multilingual-e5-large. Must match the model the database was built with.</label><input id="s_model_rag" placeholder="(default: Xenova/multilingual-e5-large)">
  <label>Model precision (RAG_DTYPE) – empty = automatic (q8 on CPU, fp16 on GPU, then whatever the database was built with)</label><input id="s_dtype" placeholder="(automatic)">
  <label>Embedding runs on (RAG_DEVICE) – for building the RAG database</label><select id="s_dev"><option value="cpu">CPU</option><option value="dml">GPU – NVIDIA/AMD/Intel (DirectML) – only if the GPU speed test was faster</option></select>
  <label>PDF engine for new books (PDF_ENGINE)</label><select id="s_pdf"><option value="standard">standard – PyMuPDF + Tesseract (fast, any computer)</option><option value="docling">Docling – tables, layout, better OCR (needs install; fast on NVIDIA)</option></select>
  <div id="s_hw" class="sub" style="margin-top:6px"></div>
  <label>Add converted / cleaned books to the RAG database automatically (RAG_AUTO_INGEST)</label><select id="s_rag"><option value="1">on – books are searchable in Jan right away</option><option value="0">off – only Markdown (faster; build the database later)</option></select>
  <div style="margin-top:12px;display:flex;gap:8px"><button class="run" onclick="saveSet()">Save</button><button class="lnk" onclick="document.getElementById('setm').style.display='none'">Cancel</button></div>
  <p class="sub" style="margin-top:10px">Saved in panel_podesavanja.json in the MCP folder.</p></div></div></div>
<script>
let META=null, OFF=0, JOBID=null, ST=null;
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const dot=(c,t)=>`<i class="dot ${c}" title="${esc(t)}"></i>`;
async function api(u,b){const r=await fetch(u,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{});
 const ct=r.headers.get('content-type')||'';const d=ct.includes('json')?await r.json():await r.text();if(!r.ok)throw new Error(d.error||d);return d;}
function domSel(id,opt){return `<select id="${id}">${opt?'<option value="">all domains</option>':''}${META.domains.map(o=>`<option ${!opt&&o=='Python'?'selected':''}>${esc(o)}</option>`).join('')}</select>`}

/* ---------- pipeline stages (what the running job is doing right now) ---------- */
const PIPES={
 convert:[['Read & OCR','PDF/EPUB pages → text'],['Filter & clean','headers, index, TOC, paragraphs'],['Fix code','Qwen: indentation + PEP8'],['RAG: chunk + embed','split, vectors, store'],['Book done','next book']],
 clean:[['Filter & clean','headers, index, TOC, paragraphs'],['Fix code','Qwen: indentation + PEP8'],['RAG: chunk + embed','split, vectors, store'],['Book done','next book']],
 rag:[['RAG: chunk + embed','split, vectors, store'],['Book done','next book']],
 knowledge:[['Search books','RAG queries per topic'],['Merge & write','Qwen writes the page'],['Test code','run examples (Docker)'],['Page done','next topic']]};
function stageOf(kind,txt){const t=txt||'';
 if(kind=='convert'){if(/adding to the RAG/.test(t))return 3;if(/Qwen: code/.test(t))return 2;if(/cleaning code|text cleaned/.test(t))return 1;if(/\bpage\b|OCR|EPUB|epub|section/.test(t))return 0;if(/✅ \(|❌/.test(t))return 4;return -1;}
 if(kind=='clean'){if(/adding to the RAG|RAG/.test(t)&&!/Qwen/.test(t))return 2;if(/Qwen: code/.test(t))return 1;if(/text cleaned|cleaning|\[\d+\/\d+\]/.test(t))return 0;if(/✅/.test(t))return 3;return -1;}
 if(kind=='rag'){if(/✅|ok/.test(t))return 1;return 0;}
 if(kind=='knowledge'){if(/running the code examples/.test(t))return 2;if(/Qwen is writing/.test(t))return 1;if(/search|starting the RAG/.test(t))return 0;if(/OK |✅/.test(t))return 3;return -1;}
 return -1;}
let lastStage=-1, lastCount='';
function drawPipe(kind,busy,lines,cur){
 const P=PIPES[kind];if(!P){$('pipebox').style.display='none';return;}
 $('pipebox').style.display='';
 // lines of the CURRENT book/topic only (since its last [n/N] line); the stages it reached stay lit
 let k=lines.length-1;while(k>=0&&!/\[\d+\/\d+\]/.test(lines[k]))k--;
 const mine=(k>=0?lines.slice(k):lines.slice(-8)).concat(cur?[cur]:[]);
 let s=-1;for(const l of mine){const x=stageOf(kind,l);if(x>s)s=x;}
 const fin=mine.some(l=>/✅|❌/.test(l));if(fin)s=P.length-1;
 if(s<0)s=lastStage;lastStage=s;
 const txt=mine.join('\n');const ragI=P.findIndex(x=>x[0].startsWith('RAG'));
 const ragSkip=ragI>=0&&(/NOT added to RAG|RAG off|RAG database does not exist/.test(txt)||(fin&&!/adding to the RAG/.test(txt)));
 const all=(lines.join('\n')+'\n'+(cur||''));const ms=[...all.matchAll(/\[(\d+)\/(\d+)\]/g)];
 if(ms.length){const m=ms[ms.length-1];lastCount=`${kind=='knowledge'?'Topic':'Book'} ${m[1]} of ${m[2]}`;$('barfill').style.width=(100*(+m[1]-1+(s>=0?(s+1)/P.length:0))/+m[2]).toFixed(1)+'%';}
 $('cnt').textContent=(busy?'':'(finished) ')+lastCount;
 $('pipe').innerHTML=P.map(([n,d],i)=>{const skip=i==ragI&&ragSkip&&(i<=s||!busy);
  const c=skip?'skip':(!busy||i<s||(fin&&i==s))?'done':i==s?'now':'';
  return `<div class="stg ${c}"><b>${n}</b>${d}${skip?'<i>skipped – no RAG database yet / auto-add off</i>':''}</div>`;}).join('');}
let ALL_LINES=[];

async function build(){
 META=await api('/api/meta');
 $('hdr').textContent=META.mcp;
 $('nav').innerHTML=META.sections.map(([n,naz])=>`<button onclick="document.getElementById('sec${n}').scrollIntoView({behavior:'smooth'})">${n}. ${esc(naz)}</button>`).join('');
 let h='';
 for(const [n,naz,when] of META.sections){
  h+=`<div class="card" id="sec${n}"><h2><span class="n">${n}</span>${esc(naz)}</h2><p class="sub">${esc(when)}</p>`;
  for(const [id,a] of Object.entries(META.actions)){ if(a.section!=n)continue;
   let pr='';const ps=a.params||[];
   if(ps.includes('domain'))pr+=`<span class="sub" style="margin:0">Domain:</span>`+domSel('p_'+id+'_domain');
   if(ps.includes('domain_opt'))pr+=`<span class="sub" style="margin:0">Domain:</span>`+domSel('p_'+id+'_domain',true);
   if(ps.includes('topic'))pr+=`<span class="sub" style="margin:0">Topic:</span><select id="p_${id}_topic" style="max-width:320px"></select>`;
   if(ps.includes('profile'))pr+=`<span class="sub" style="margin:0">Profile:</span><select id="p_${id}_profile"><option value="">automatic (by folder name)</option>${(META.profiles||[]).map(o=>`<option>${esc(o)}</option>`).join('')}</select>`;
   if(ps.includes('name'))pr+=`<span class="sub" style="margin:0">Name:</span><input id="p_${id}_name" placeholder="Medicine" style="width:150px">`;
   if(ps.includes('newprofile'))pr+=`<span class="sub" style="margin:0">Profile:</span><select id="p_${id}_newprofile"><option value="__new__">✨ new profile for this area (LLM drafts it)</option><option value="">automatic (by name)</option>${(META.profiles||[]).map(o=>`<option>${esc(o)}</option>`).join('')}</select>`;
   if(ps.includes('book'))pr+=`<span class="sub" style="margin:0">Book (part of the PDF name):</span><input id="p_${id}_book" placeholder="Encyclopedia of Chart Patterns" style="width:260px">`;
   if(ps.includes('books'))pr+=`<span class="sub" style="margin:0">Books:</span><input id="p_${id}_books" type="number" value="1" min="1" max="50" style="width:60px">`;
   if(ps.includes('count'))pr+=`<span class="sub" style="margin:0">Topics:</span><input id="p_${id}_count" type="number" value="40" style="width:70px">`;
   const btn=a.ui?`<button class="run sec" data-ui="${id}" onclick="openDup()">Open</button>`
     :a.open?`<button class="run" onclick="openView('${id}')">Open</button><button class="lnk" onclick="run('${id}')">Rebuild</button>`
     :`<button class="run" data-a="${id}" onclick="run('${id}')">Run</button>`;
   h+=`<div class="act" id="act_${id}"><div class="nm">${esc(a.name)}${a.vpn?'<span class="vpn">LLM</span>':''}</div>
    <div class="bt">${btn}${a.has_file?`<button class="lnk" onclick="showFile('${id}')">Show report</button>`:''}</div>
    <div class="ds"><b>What:</b> ${esc(a.what)}<br><b>When:</b> ${esc(a.when)} <b>Why:</b> ${esc(a.why)} <b>Takes:</b> ${esc(a.duration)}</div>
    ${pr?`<div class="pr">${pr}</div>`:''}</div>`;}
  h+='</div>';}
 $('sections').innerHTML=h;
 const zt=$('p_k_topic_domain'); if(zt){zt.onchange=loadTopics;loadTopics();}
}
async function loadTopics(){const o=$('p_k_topic_domain').value;const t=await api('/api/topics?domain='+encodeURIComponent(o));
 $('p_k_topic_topic').innerHTML=t.length?t.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join(''):'<option value="">(this domain has no topic map)</option>';}
function params(id){const p={};for(const k of ['domain','topic','count','profile','books','book','name','newprofile']){const e=$('p_'+id+'_'+k);if(e)p[k]=e.value;}return p;}
function openView(id){const a=META.actions[id];const p=params(id);if(!p)return;
 const u=a.open.replace('{domain}',encodeURIComponent(p.domain||''));
 window.open(u,'mm_'+(p.domain||''),'width=1500,height=950');}
async function run(id){const a=META.actions[id];
 if(a.vpn && ST && !ST.qwen && !confirm('The LLM server does not respond (server off / VPN?). The job will run without Qwen or fail. Run anyway?'))return;
 if(a.confirm && !confirm(a.confirm))return;
 try{await api('/api/run',{action:id,params:params(id)});poll(true);}catch(e){alert(e.message)}}
async function stopJob(){if(confirm('Stop the job? Finished work is kept; the next run continues where it stopped.'))await api('/api/stop',{});}
let INPOLL=false;
async function poll(once){
 if(INPOLL){if(!once)setTimeout(()=>poll(),1000);return;}   // one request at a time, so no line is shown twice
 INPOLL=true;
 try{let j=await api('/api/job?since='+OFF);
  if(j.info&&JOBID!==j.info.id){JOBID=j.info.id;OFF=0;ALL_LINES=[];lastStage=-1;lastCount='';$('log').innerHTML='';
   j=await api('/api/job?since=0');}   // a new job: start its output from the first line (the loop keeps running)
  const busy=j.running;document.querySelectorAll('button.run[data-a]').forEach(b=>b.disabled=busy);
  $('stopb').style.display=busy?'':'none';
  if(j.info){const o=j.info.result;$('jt').textContent=(busy?'⏳ Running: ':(o=='ok'?'✅ Finished: ':o=='stopped'?'⏹ Stopped: ':o?'⚠ Failed: ':'Last: '))+j.info.name;
}
  if(j.lines.length){const L=$('log');const atB=L.scrollTop+L.clientHeight>=L.scrollHeight-30;
   const old=$('cur');if(old)old.remove();L.insertAdjacentHTML('beforeend',j.lines.map(esc).join('\n')+'\n');OFF=j.total;ALL_LINES=ALL_LINES.concat(j.lines).slice(-400);if(atB)L.scrollTop=L.scrollHeight;}
  let t=$('cur');if(!t){$('log').insertAdjacentHTML('beforeend','<span id="cur"></span>');t=$('cur');}t.textContent=j.current||'';
  if(j.info)drawPipe(j.info.stages,busy,ALL_LINES,j.current);
  if(!busy&&window._wasBusy){refresh(1);loadHist();if(j.info&&j.info.action==='new_area')build();} window._wasBusy=busy;
 }catch(e){}
 INPOLL=false;
 if(!once){setTimeout(()=>poll(),1000);}
}
async function refresh(force){
 $('upd').textContent='updating…';
 const s=await api('/api/status'+(force?'?refresh=1':''));ST=s;
 $('upd').textContent='updated '+s.time;
 const tile=(c,v,l)=>`<div class="tile"><div class="v">${c?dot(c,l):''}${v}</div><div class="l">${l}</div></div>`;
 $('sys').innerHTML=
  tile(s.waiting?'y':'g', s.waiting,'books waiting to convert')+
  tile(s.md_cleaned==s.md_total?'g':'y', `${s.md_cleaned}/${s.md_total}`,'Markdown files cleaned')+
  tile(s.qwen?'g':'r', s.qwen?'online':'offline','LLM server')+
  tile(s.docker=='ok'?'g':s.docker=='off'?'o':'r', s.docker,'Docker code tests')+
  tile(s.disk_gb<25?'r':s.disk_gb<60?'y':'g', s.disk_gb+' GB','free disk space')+
  tile(s.settings.RAG_AUTO_INGEST=='0'?'y':'g', s.settings.RAG_AUTO_INGEST=='0'?'off':'on','auto-add to RAG');
 let h='<tr><th>Domain</th><th class="c">Books</th><th class="c">Encyclopedia</th><th class="c">Topics done</th><th class="c">New books</th><th class="c">Code examples</th><th></th></tr>';
 for(const z of s.knowledge){
  if(!z.has_map){
   h+=`<tr><td><b>${esc(z.domain)}</b></td><td class="c">${z.books}</td><td class="c">${dot(z.books>=10?'r':'o', z.books>=10?'no encyclopedia yet':'too few books for an encyclopedia')}</td>
    <td class="c">–</td><td class="c">${dot('o','n/a')}</td><td class="c">${dot('o','n/a')}</td><td></td></tr>`;continue;}
  const full=z.done==z.topic, enc=z.error?'r':full?'g':'y';
  h+=`<tr><td><b>${esc(z.domain)}</b></td><td class="c">${z.books}</td>
   <td class="c">${dot(enc, z.error?z.error+' topics failed':full?'complete':(z.topic-z.done)+' topics missing')}</td>
   <td class="c">${z.done} / ${z.topic}</td>
   <td class="c">${z.new_books?dot('y',z.new_books+' new books since the encyclopedia was made')+' '+z.new_books:dot('g','no new books')}</td>
   <td class="c">${z.code_failures?dot('y',z.code_failures+' examples do not run')+' '+z.code_failures+' failing':dot('g','all tested examples run')}</td>
   <td><button class="lnk" onclick="showFile('k_status','${esc(z.domain)}')">index</button></td></tr>`;}
 $('dom').innerHTML=h;
 $('recs').innerHTML=s.next_steps.map(r=>`<div class="rec ${r.step=='!'?'warn':''}"><span class="k">${esc(r.step)}</span><span class="t">${esc(r.text)}</span>${r.action?`<button class="lnk" onclick="go('${r.action}')">go →</button>`:''}</div>`).join('');
}
function go(id){const a=$('act_'+id);if(a){a.scrollIntoView({behavior:'smooth',block:'center'});a.style.background='#fff7d6';setTimeout(()=>a.style.background='',2500);}}
async function loadHist(){const h=await api('/api/history');
 $('hist').innerHTML='<tr><th>When</th><th>Job</th><th>Duration</th><th>Result</th><th></th></tr>'+h.map(r=>{
  const res=r.result=='ok'?dot('g','ok')+' ok':r.result=='stopped'?dot('y','stopped')+' stopped':dot('r','failed')+' failed';
  const d=r.duration_s>=3600?(r.duration_s/3600).toFixed(1)+' h':r.duration_s>=60?Math.round(r.duration_s/60)+' min':r.duration_s+' s';
  return `<tr><td>${r.start.replace('T',' ').slice(5,16)}</td><td>${esc(r.name)}</td><td>${d}</td><td>${res}</td>
  <td><button class="lnk" onclick="showLog('${r.log}','${esc(r.name)}')">output</button></td></tr>`}).join('');}
async function showLog(id,n){$('mt').textContent=n;$('mb').textContent=await api('/api/log?id='+encodeURIComponent(id));$('mod').style.display='flex';}
async function showFile(a,dom){const o=dom||($('p_'+a+'_domain')||{}).value||'';$('mt').textContent=META.actions[a].name+(o?' · '+o:'');
 $('mb').textContent=await api('/api/file?action='+a+'&domain='+encodeURIComponent(o));$('mod').style.display='flex';}
function closeM(){$('mod').style.display='none'}
function openSet(){const s=ST.settings;$('s_url').value=s.JAN_API_URL;$('s_model').value=s.JAN_MODEL;$('s_dock').value=s.KNOWLEDGE_CODE_DOCKER=='1'?'1':'0';$('s_rag').value=s.RAG_AUTO_INGEST=='0'?'0':'1';$('s_db').value=s.RAG_DB_PATH||'';$('s_model_rag').value=s.RAG_MODEL_NAME||'';$('s_dtype').value=s.RAG_DTYPE||'';$('s_dev').value=s.RAG_DEVICE=='dml'?'dml':'cpu';$('s_pdf').value=s.PDF_ENGINE=='docling'?'docling':'standard';
 const I={yes:'✅',slow:'🟡',no:'❌',on:'🟢'};const hw=(META.hw||[]).filter(o=>o.id=='embed_gpu'||o.id=='docling');
 $('s_hw').innerHTML=hw.length?'<b>This computer (hardware check):</b><br>'+hw.map(o=>`${I[o.verdict]||''} ${esc(o.name)} – ${esc(o.why)}`).join('<br>'):'Run step 8 → “What can this computer run?” to see what the GPU / Docling options can do here.';
 $('setm').style.display='flex'}
async function saveSet(){await api('/api/settings',{JAN_API_URL:$('s_url').value,JAN_MODEL:$('s_model').value,KNOWLEDGE_CODE_DOCKER:$('s_dock').value,RAG_AUTO_INGEST:$('s_rag').value,RAG_DB_PATH:$('s_db').value,RAG_MODEL_NAME:$('s_model_rag').value,RAG_DTYPE:$('s_dtype').value,RAG_DEVICE:$('s_dev').value,PDF_ENGINE:$('s_pdf').value});$('setm').style.display='none';refresh(1)}

/* ---------- duplicates review ---------- */
let DUP={plan:[],check:[]}, DIRTY=false;
async function openDup(){DUP=await api('/api/dup');DIRTY=false;$('dupm').style.display='flex';dupListView();}
function dupClose(){if(DIRTY&&!confirm('You have unsaved decisions. Close without saving?'))return;$('dupm').style.display='none';refresh(1);}
const kindPill=k=>k=='duplicate'?'<span class="pill pg">same book</span>':k&&k.startsWith('other')?'<span class="pill py">other edition / partly same</span>':'<span class="pill py">'+esc(k||'manual')+'</span>';
function dupListView(){
 $('dupback').style.display='none';$('dupt').textContent='Review duplicates – approve each pair';
 const P=DUP.plan, open=P.filter(x=>x.exists), moved=P.length-open.length;
 let h=`<p class="intro">🔴 red = goes to _duplicates · 🟢 green = stays. <b>Compare</b> shows both books. Nothing moves until “Apply approved duplicates”.</p>`;
 if(P.length&&!open.length)h+=`<p class="note">All ${P.length} pairs of this plan were already moved. Run <b>Find duplicates</b> (step 2) for a domain to get a new plan.</p>`;
 else if(moved)h+=`<p class="sub" style="margin:0 0 8px">${moved} pairs already moved – <label><input type="checkbox" id="showmoved" ${window.SHOWMOVED?'checked':''} onchange="window.SHOWMOVED=this.checked;dupListView()"> show them</label></p>`;
 h+=`<table class="dp"><tr><th style="width:70px">Approve</th><th>Goes to _duplicates</th><th>Stays in Documents</th><th style="width:80px">Similarity</th><th style="width:170px">Type</th><th style="width:150px"></th></tr>`;
 P.forEach((it,i)=>{if(!it.exists&&!window.SHOWMOVED&&open.length)return;h+=`<tr class="${it.exists?'':'done'}"><td><input type="checkbox" ${it.approved?'checked':''} ${it.exists?'':'disabled'} onchange="DUP.plan[${i}].approved=this.checked;DIRTY=true;dupBar()"></td>
  <td style="color:#b42318;word-break:break-all">${esc(it.drop)}${it.exists?'':' <i>(already moved)</i>'}</td>
  <td style="color:#067647;word-break:break-all">${esc(it.keep)}${it.keep_exists===false?' <span class="pill pred">missing!</span>':''}</td>
  <td>${Math.round((it.similarity||0)*100)}%</td><td>${kindPill(it.kind)}</td>
  <td>${it.exists?`<button class="mini" onclick="dupCompare('p',${i})">Compare</button> <button class="mini" onclick="dupSwap(${i})">Swap</button>`:''}</td></tr>`;});
 if(!P.length)h+=`<tr><td colspan="6" class="sub">No plan yet – run “Find duplicates” first.</td></tr>`;
 h+='</table>';
 if(DUP.check.length){h+=`<h3 style="font-size:14px;margin:18px 0 4px">To check manually – similar content, different titles (not in the plan)</h3>
  <table class="dp"><tr><th>Book A</th><th>Book B</th><th style="width:80px">Similarity</th><th style="width:220px"></th></tr>`;
  DUP.check.forEach((c,i)=>{h+=`<tr><td style="word-break:break-all">${esc(c.a)}</td><td style="word-break:break-all">${esc(c.b)}</td><td>${Math.round(c.similarity*100)}%</td>
   <td><button class="mini" onclick="dupCompare('c',${i})">Compare</button></td></tr>`;});
  h+='</table>';}
 $('dupbody').innerHTML=h;dupBar();}
function dupBar(){const P=DUP.plan.filter(x=>x.exists);const a=P.filter(x=>x.approved).length;
 $('dupbar').innerHTML=`<span style="flex:1">${a} of ${P.length} open pairs approved</span>
  <button class="run sec" ${P.length?'':'disabled'} onclick="DUP.plan.forEach(x=>{if(x.exists)x.approved=true});DIRTY=true;dupListView()">Approve all</button>
  <button class="run sec" ${P.length?'':'disabled'} onclick="DUP.plan.forEach(x=>x.approved=false);DIRTY=true;dupListView()">Reject all</button>
  <button class="run" ${P.length?'':'disabled'} onclick="dupSave()">Save decisions</button>`;}
function dupSwap(i){const it=DUP.plan[i];[it.drop,it.keep]=[it.keep,it.drop];it.kind=(it.kind||'')+'';DIRTY=true;
 it.exists=true;dupListView();}
async function dupSave(){try{const r=await api('/api/dup',{plan:DUP.plan.filter(x=>x.exists)});DIRTY=false;
 alert(`Saved. ${r.approved} pairs approved.\nNext: “Apply approved duplicates” in step 2.`);DUP=await api('/api/dup');dupListView();}catch(e){alert(e.message)}}
async function dupCompare(src,i){
 const it=src=='p'?DUP.plan[i]:DUP.check[i];
 const A=src=='p'?it.drop:it.a, B=src=='p'?it.keep:it.b;
 $('dupback').style.display='';$('dupt').textContent='Compare side by side';
 $('dupbody').innerHTML='<p class="sub">Loading both books…</p>';
 const [a,b]=await Promise.all([api('/api/books?rel='+encodeURIComponent(A)),api('/api/books?rel='+encodeURIComponent(B))]);
 const card=(k,role)=>!k.exists?`<div class="bk"><h3>${esc(k.rel)}</h3><p>File not found.</p></div>`:
  `<div class="bk ${role}"><h3>${role=='keep'?'🟢 STAYS':role=='drop'?'🔴 GOES':'📘'} · ${esc(k.file_name)}</h3>
   <div class="meta">Folder: <b>${esc(k.folder)}</b> · ${k.mb} MB · ${k.words.toLocaleString()} words · ${k.code_blocks} code blocks · year: <b>${esc(k.year)}</b> · edition: <b>${esc(k.edition)}</b></div>
   <b style="font-size:13px">Headings</b><ul>${k.headings.map(x=>'<li>'+esc(x)+'</li>').join('')}</ul>
   <b style="font-size:13px">Beginning of the text</b><pre>${esc(k.start)}</pre>
   <b style="font-size:13px">Middle of the book</b><pre>${esc(k.middle)}</pre></div>`;
 const sim=Math.round((it.similarity||0)*100);
 $('dupbody').innerHTML=`<p class="sub" style="margin:0 0 8px">Content similarity: <b>${sim}%</b>. Compare size, year, edition, headings and the middle of the book – the beginning often differs (cover, preface) even for the same book.</p>
  <div class="cmp">${card(a,src=='p'?'drop':'')}${card(b,src=='p'?'keep':'')}</div>`;
 if(src=='p'){
  $('dupbar').innerHTML=`<span style="flex:1"></span>
   <button class="run" onclick="DUP.plan[${i}].approved=true;DIRTY=true;dupListView()">✓ Approve (red goes, green stays)</button>
   <button class="run sec" onclick="dupSwap(${i});DUP.plan[${i}].approved=true;dupListView()">⇄ Keep the red one instead</button>
   <button class="run sec" onclick="DUP.plan[${i}].approved=false;DIRTY=true;dupListView()">✗ Not a duplicate – keep both</button>`;
 }else{
  $('dupbar').innerHTML=`<span style="flex:1">Same book? Choose which copy stays:</span>
   <button class="run sec" onclick="dupAdd('${esc(B)}','${esc(A)}',${it.similarity})">Keep left (A)</button>
   <button class="run sec" onclick="dupAdd('${esc(A)}','${esc(B)}',${it.similarity})">Keep right (B)</button>
   <button class="run sec" onclick="dupListView()">Different books – keep both</button>`;}
}
function dupAdd(drop,keep,sim){DUP.plan.push({drop:drop,keep:keep,similarity:sim,kind:'manual',approved:true,exists:true,keep_exists:true});
 DUP.check=DUP.check.filter(c=>!((c.a==drop&&c.b==keep)||(c.a==keep&&c.b==drop)));DIRTY=true;dupListView();}
(async()=>{await build();await refresh();loadHist();poll();setInterval(()=>refresh(),60000);})();
</script></body></html>"""


def open_window(url: str) -> None:
    """The panel in its own app window (Edge/Chrome --app: no tabs, no address bar); else the normal browser."""
    if os.environ.get("MCP_NO_BROWSER"):
        return
    cands = [os.path.expandvars(p) for p in (
        r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe", r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        r"%ProgramFiles%\Google\Chrome\Application\chrome.exe", r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
        r"%LocalAppData%\Google\Chrome\Application\chrome.exe")]
    for exe in cands:
        if os.path.isfile(exe):
            try:
                subprocess.Popen([exe, f"--app={url}", "--window-size=1500,950",
                                  f"--user-data-dir={PANEL_DIR / 'window_profile'}"])   # own profile = own window + icon
                return
            except Exception:
                break
    webbrowser.open(url)


def main():
    PANEL_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:{PORT}"
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    except OSError:
        print(f"The panel is already running (port {PORT}) – opening its window.")
        open_window(url)
        return
    print(f"MCP LocalRAG panel is running: {url}\nThis window can stay minimised. Closing it stops the panel (and the running job).")
    threading.Timer(1.0, lambda: open_window(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        JOB.stop()


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):        # Windows pipes/files are cp1252: never crash on emoji
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    main()
