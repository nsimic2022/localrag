#!/usr/bin/env python3
"""
knowledge_mcp_server.py  -  merges the knowledge of hundreds of books into one "encyclopedia" per domain.

Idea (Karpathy "LLM Wiki" + RAPTOR, on top of the existing RAG database)
------------------------------------------------------------------------
  RAG_DB (already embedded)                         <- READ only, via mcp-local-rag
        │
  1) TOPIC MAP   Qwen builds ~100 topics from the chapter titles of all books (you can edit it)
  2) SEARCH      several RAG queries per topic -> best passages from DIFFERENT books
  3) DUPLICATES  identical / nearly identical passages are dropped (50 books say the same about for loops)
  4) CONTEXT     neighbouring chunks are read around every passage (whole paragraph, not a sentence)
  5) MERGE       Qwen writes ONE page per topic, with sources [K1], [K2]...
        │
  Documents/_Knowledge/<Domain>/NNN_topic.md  -> automatically into RAG (Qwen in Jan finds it)

Books are NEVER deleted and the database is not changed – duplicates disappear only in the merged knowledge.
Everything can be stopped and continued (state in _state.json).

Usage
-----
  python knowledge_mcp_server.py                         -> MCP server (stdio, for Jan)
  python knowledge_mcp_server.py --check                 -> check: RAG, Qwen server, folders
  python knowledge_mcp_server.py --map Python [--topics 100] [--force]
  python knowledge_mcp_server.py --probe Python "asyncio gather"   -> search only, no Qwen
  python knowledge_mcp_server.py --topic Python asyncio [--force]
  python knowledge_mcp_server.py --all Python [--limit 10] [--force]
  python knowledge_mcp_server.py --update Python               -> new topics + write them (one step)
  python knowledge_mcp_server.py --new-topics Python [--apply]
  python knowledge_mcp_server.py --test-code Python [topic]
  python knowledge_mcp_server.py --status Python
"""

from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import contextlib
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                    format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("knowledge")

SCRIPT_DIR = Path(__file__).resolve().parent
# scripts live in MCP\app\, the data (Documents, RAG_DB, …) in MCP\ – also works if the scripts are directly in MCP\
APP_DIR = Path(__file__).resolve().parent
ROOT_DIR = APP_DIR.parent if APP_DIR.name.lower() == "app" else APP_DIR

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def _dir(base: Path, new: str, old: str) -> Path:
    """English folder name; the old Serbian one is used only if it still exists and the new one does not."""
    n, o = base / new, base / old
    return o if (o.exists() and not n.exists()) else n


def _env(new: str, old: str, default: str) -> str:
    """Environment variable with its old Serbian name as a fallback."""
    return os.environ.get(new, os.environ.get(old, default))


DOCUMENTS = Path(os.environ.get("OUTPUT_DIR", os.environ.get("BASE_DIR", str(_dir(ROOT_DIR, "Documents", "Dokumenti")))))
KNOWLEDGE_DIR = Path(_env("KNOWLEDGE_DIR", "ZNANJE_DIR", str(_dir(DOCUMENTS, "_Knowledge", "_Znanje"))))
RAG_DB_PATH = Path(os.environ.get("RAG_DB_PATH", os.environ.get("DB_PATH", str(_dir(ROOT_DIR, "RAG_DB", "RAG_Baza")))))
RAG_CACHE_DIR = Path(os.environ.get("RAG_CACHE_DIR", os.environ.get("CACHE_DIR", str(_dir(ROOT_DIR, "Models", "Modeli")))))
RAG_NPX = os.environ.get("RAG_NPX", "")
RAG_CMD = os.environ.get("RAG_CMD", "")          # (for tests) JSON list command instead of npx mcp-local-rag

LLM_API_URL = os.environ.get("LLM_API_URL", os.environ.get("JAN_API_URL", "http://127.0.0.1:1337/v1/chat/completions"))
LLM_MODEL = os.environ.get("LLM_MODEL", os.environ.get("JAN_MODEL", ""))
LLM_API_KEY = os.environ.get("LLM_API_KEY", os.environ.get("JAN_API_KEY", ""))
LANGUAGE = _env("KNOWLEDGE_LANGUAGE", "ZNANJE_JEZIK", "English")    # e.g. "Serbian (Latin script)"
MAX_SOURCE_CHARS = int(_env("KNOWLEDGE_MAX_SOURCE_CHARS", "ZNANJE_MAX_IZVORA", "60000"))    # ~15k tokens of sources per topic
MAX_TOKENS = int(_env("KNOWLEDGE_MAX_TOKENS", "ZNANJE_MAX_TOKENS", "8000"))
MAX_PER_BOOK = int(_env("KNOWLEDGE_MAX_PER_BOOK", "ZNANJE_MAX_PO_KNJIZI", "3"))          # passages from one book per topic
MAX_PASSAGES = int(_env("KNOWLEDGE_MAX_PASSAGES", "ZNANJE_MAX_ODLOMAKA", "40"))
AUTO_RAG = _env("KNOWLEDGE_AUTO_RAG", "ZNANJE_AUTO_RAG", "1") == "1"

LOG_FILE = KNOWLEDGE_DIR / "_knowledge.log"

# MCP SDK (1.x / 2.x / fastmcp)
MCPServerClass, MCP_FLAVOR = None, ""
for _mod, _cls in (("mcp.server.mcpserver", "MCPServer"), ("mcp.server.fastmcp", "FastMCP"), ("fastmcp", "FastMCP")):
    try:
        MCPServerClass = getattr(__import__(_mod, fromlist=[_cls]), _cls)
        MCP_FLAVOR = f"{_mod}.{_cls}"
        break
    except Exception:
        continue


def _log(line: str) -> None:
    logger.info(line)
    with contextlib.suppress(Exception):
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}\n")


def _slug(s: str) -> str:
    s = s.lower()
    for a, b in (("č", "c"), ("ć", "c"), ("š", "s"), ("ž", "z"), ("đ", "dj")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60] or "topic"


def _domain_dir(domain: str) -> Path:
    return KNOWLEDGE_DIR / domain


try:
    import migrate_to_english as _mig          # converts old Serbian data files when they are read
except Exception:                              # pragma: no cover
    _mig = None


# ===================================================================
#  RAG client – talks to mcp-local-rag over stdio (JSON-RPC)
# ===================================================================

def _find_npx() -> Optional[str]:
    if RAG_NPX:
        return RAG_NPX if Path(RAG_NPX).exists() else None
    found = shutil.which("npx")
    if found:
        return found
    home = Path.home()
    cands = [Path(r"C:\Program Files\nodejs\npx.cmd"), home / "nodejs" / "npx.cmd", home / "AppData/Roaming/npm/npx.cmd"]
    for root in (home / "nodejs", SCRIPT_DIR / "nodejs", ROOT_DIR / "nodejs"):
        with contextlib.suppress(Exception):
            cands += sorted(root.glob("node-v*/npx.cmd"), reverse=True)
    return next((str(c) for c in cands if c.exists()), None)


class RagError(RuntimeError):
    pass


class RagClient:
    """Starts its own mcp-local-rag (same database, read + ingest of our pages)."""

    def __init__(self) -> None:
        if RAG_CMD:
            cmd = json.loads(RAG_CMD)
        else:
            npx = _find_npx()
            if not npx:
                raise RagError("npx not found – see GUIDE.md 2.3 (portable Node.js)")
            cmd = [npx, "-y", "mcp-local-rag@0.23.5"]
        if not RAG_DB_PATH.exists():
            raise RagError(f"RAG database does not exist: {RAG_DB_PATH}")
        env = dict(os.environ, BASE_DIR=str(DOCUMENTS), DB_PATH=str(RAG_DB_PATH), CACHE_DIR=str(RAG_CACHE_DIR))
        env["MODEL_NAME"] = os.environ.get("RAG_MODEL_NAME", "Xenova/multilingual-e5-large")     # must be the same model the database was built with
        dt = os.environ.get("RAG_DTYPE", "")
        if not dt:                                    # the precision the database was built with
            with contextlib.suppress(Exception):
                dt = json.loads((RAG_DB_PATH / "_model.json").read_text(encoding="utf-8")).get("RAG_DTYPE", "")
        env["RAG_DTYPE"] = dt or "q8"
        env["PATH"] = str(Path(cmd[0]).parent) + os.pathsep + env.get("PATH", "")
        kw = {}
        if sys.platform == "win32":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env=env, cwd=str(DOCUMENTS), text=True, encoding="utf-8", errors="replace", **kw)
        self.q: "queue.Queue[Optional[str]]" = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        self._id = 0
        self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "knowledge-mcp", "version": "1"}}, timeout=600)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

    def _reader(self):
        for line in self.p.stdout:
            self.q.put(line)
        self.q.put(None)

    def _send(self, msg: dict):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def _rpc(self, method: str, params: dict, timeout: float = 300):
        self._id += 1
        rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        end = time.time() + timeout
        while True:
            left = end - time.time()
            if left <= 0:
                raise RagError(f"mcp-local-rag does not answer ({method}, {timeout}s)")
            try:
                line = self.q.get(timeout=left)
            except queue.Empty:
                continue
            if line is None:
                raise RagError("mcp-local-rag stopped (check npx / DB_PATH)")
            line = line.strip()
            if not line.startswith("{"):
                continue
            with contextlib.suppress(json.JSONDecodeError):
                msg = json.loads(line)
                if msg.get("id") == rid:
                    if "error" in msg:
                        raise RagError(str(msg["error"].get("message", msg["error"]))[:300])
                    return msg.get("result", {})

    def _tool(self, name: str, args: dict, timeout: float = 300):
        res = self._rpc("tools/call", {"name": name, "arguments": args}, timeout)
        text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
        if res.get("isError"):
            raise RagError(text[:300])
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    def query(self, q: str, limit: int = 30, scope: Optional[str] = None) -> List[dict]:
        args = {"query": q, "limit": max(1, min(100, limit))}
        if scope:
            args["scope"] = scope
        r = self._tool("query_documents", args)
        return r if isinstance(r, list) else r.get("results", []) if isinstance(r, dict) else []

    def neighbors(self, file_path: str, idx: int, before: int = 3, after: int = 5) -> List[dict]:
        r = self._tool("read_chunk_neighbors", {"filePath": file_path, "chunkIndex": idx, "before": before, "after": after})
        return r if isinstance(r, list) else []

    def ingest(self, file_path: Path) -> str:
        r = self._tool("ingest_file", {"filePath": str(file_path)}, timeout=900)
        return f"{r.get('chunkCount', '?')} chunks" if isinstance(r, dict) else str(r)[:100]

    def close(self):
        with contextlib.suppress(Exception):
            self.p.stdin.close()
        with contextlib.suppress(Exception):
            self.p.terminate()
            self.p.wait(timeout=10)


# ===================================================================
#  LLM (Qwen on the server, OpenAI API)
# ===================================================================

class LLMError(RuntimeError):
    pass


def _http_json(method: str, url: str, payload: Optional[dict] = None, timeout: float = 900):
    headers = {"Content-Type": "application/json"}
    if LLM_API_KEY:
        headers["Authorization"] = f"Bearer {LLM_API_KEY}"
    req = urllib.request.Request(url, method=method, headers=headers,
                                 data=json.dumps(payload).encode() if payload is not None else None)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = ""
        with contextlib.suppress(Exception):
            body = e.read().decode("utf-8", "replace")
            j = json.loads(body)
            body = j.get("message") or (j.get("error") or {}).get("message") or body
        raise LLMError(f"HTTP {e.code}: {str(body)[:400]}") from None
    except Exception as e:
        raise LLMError(f"{type(e).__name__}: {e} (LLM server reachable?)") from None


_MODEL_CACHE: Optional[str] = None


def llm_model() -> str:
    global _MODEL_CACHE
    if LLM_MODEL:
        return LLM_MODEL
    if _MODEL_CACHE:
        return _MODEL_CACHE
    base = LLM_API_URL.split("/chat/completions")[0]
    ids = [m.get("id", "") for m in _http_json("GET", f"{base}/models", timeout=10).get("data", [])]
    if not ids:
        raise LLMError("the server has no model")
    _MODEL_CACHE = next((i for i in ids if "qwen" in i.lower()), ids[0])
    return _MODEL_CACHE


def llm_chat(system: str, user: str, max_tokens: int = MAX_TOKENS, temperature: float = 0.3) -> str:
    payload = {
        "model": llm_model(), "temperature": temperature, "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        **config.no_think(),     # Qwen3.x: no "thinking out loud" (faster)
    }
    try:
        data = _http_json("POST", LLM_API_URL, payload)
    except LLMError as e:
        if "chat_template_kwargs" in str(e) or "enable_thinking" in str(e):
            payload.pop("chat_template_kwargs", None)
            data = _http_json("POST", LLM_API_URL, payload)
        else:
            raise
    try:
        content = data["choices"][0]["message"]["content"] or ""
    except Exception:
        raise LLMError(f"unexpected answer: {str(data)[:300]}")
    return re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()


def _json_from(text: str):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    with contextlib.suppress(Exception):
        return json.loads(text)
    m = re.search(r"\{.*\}|\[.*\]", text, re.S)
    cand = m.group(0) if m else text
    for fix in (lambda t: t,
                lambda t: re.sub(r",\s*([}\]])", r"\1", t),                         # comma before } or ]
                lambda t: re.sub(r"(?<=[}\]\"])\s*\n\s*(?=[{\"])", ",\n", re.sub(r",\s*([}\]])", r"\1", t))):  # missing comma
        with contextlib.suppress(Exception):
            return json.loads(fix(cand))
    raise LLMError("the model did not return valid JSON")


def llm_json(system: str, user: str, max_tokens: int, temperature: float = 0.2, attempts: int = 3):
    """Model call that must return JSON – if it is invalid, try again (up to 3 times)."""
    err = None
    for i in range(attempts):
        try:
            return _json_from(llm_chat(system, user, max_tokens=max_tokens, temperature=temperature + 0.1 * i))
        except LLMError as e:
            err = e
            _log(f"invalid JSON from the model (attempt {i + 1}/{attempts}): {e}")
    raise err


# ===================================================================
#  1) TOPIC MAP – from the chapter titles of all books
# ===================================================================

_NOISE = re.compile(r"^(chapter|poglavlje|part|section|lesson|appendix|dodatak)\s*[\divxlc]*[:.\-\s]*", re.I)
_SKIP = {"index", "contents", "table of contents", "preface", "introduction", "summary", "conclusion", "foreword",
         "acknowledgments", "acknowledgements", "about the author", "about the authors", "copyright", "dedication",
         "references", "bibliography", "exercises", "questions", "answers", "further reading", "sadrzaj", "uvod",
         "about this book", "who this book is for", "get in touch", "reviews", "download the example code files"}


def _book_files(domain: str) -> List[Path]:
    return sorted(p for p in (DOCUMENTS / domain).rglob("*.md") if "_Knowledge" not in p.parts and not p.name.startswith("_"))


def collect_headings(domain: str, top: int = 900, files: Optional[List[Path]] = None,
                     min_books: int = 2) -> Tuple[List[Tuple[str, int]], int]:
    files = _book_files(domain) if files is None else files
    per_book: Counter = Counter()
    for p in files:
        seen = set()
        with contextlib.suppress(Exception):
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.startswith(("## ", "### ", "# ")):
                    continue
                h = _NOISE.sub("", line.lstrip("#").strip())
                h = re.sub(r"^[\d.\s]+", "", h)
                h = re.sub(r"[*_`\[\]()]", "", h).strip(" :.-").lower()
                if 3 <= len(h) <= 70 and h not in _SKIP and not re.fullmatch(r"[\W\d]+", h):
                    seen.add(h)
        per_book.update(seen)
    common = [(h, c) for h, c in per_book.most_common(top) if c >= min_books]
    return common, len(files)


def _map_names(data: dict) -> List[str]:
    return [t.get("name", "") for s in data.get("sections", []) for t in s.get("topics", [])]


def _complete_map(domain: str, data: dict, lines: str, n_books: int, topic_count: int, system: str) -> dict:
    """Qwen gives ~40–50 topics in one answer; keep adding until there are ~topic_count."""
    for krug in range(6):
        have = _map_names(data)
        if len(have) >= topic_count * 0.9:
            break
        need = min(40, topic_count - len(have))
        secs = [s.get("name", "") for s in data.get("sections", [])]
        user = f"""The knowledge map of the encyclopedia for the domain "{domain}“ (iz {n_books} books) currently has these topics:
{chr(10).join("- " + h for h in have)}

Existing sections: {", ".join(secs)}

Most common chapter titles in the books (number = in how many books):
{lines}

Add {need} more NEW topics that are MISSING (do not repeat or overlap existing ones).
First cover what appears in the book chapter titles but is not covered: libraries, tools, application areas, advanced topics.
One topic = one encyclopedia page (neither too broad nor too narrow). For each, 3–5 search queries IN ENGLISH.
Put the topic into an existing section (same name) or create a new section if none fits.
Return JSON (no other text):
{{"sections": [{{"name": "...", "topics": [{{"id": "short-slug", "name": "...", "description": "...", "queries": ["..."]}}]}}]}}
Names and descriptions: {LANGUAGE}."""
        try:
            add = llm_json(system, user, 12000, 0.3)
        except Exception as e:                      # the completion is optional
            _log(f"[{domain}] map completion {krug + 1}: {e}")
            break
        known = {_slug(h) for h in have}
        by_name = {s.get("name", "").strip().lower(): s for s in data.get("sections", [])}
        added = 0
        for sek in add.get("sections", []):
            for t in sek.get("topics", []):
                if _slug(t.get("name", "")) in known or not t.get("name"):
                    continue
                known.add(_slug(t.get("name", "")))
                key = sek.get("name", "Other").strip().lower()
                if key not in by_name:
                    by_name[key] = {"name": sek.get("name", "Other"), "topics": []}
                    data.setdefault("sections", []).append(by_name[key])
                by_name[key]["topics"].append(t)
                added += 1
        _log(f"[{domain}] map completion {krug + 1}: +{added} topics (total {len(_map_names(data))})")
        if added == 0:
            break
    return data


def build_topic_map(domain: str, topic_count: int = 100, force: bool = False) -> str:
    out = _domain_dir(domain)
    mp = out / "_topic_map.json"
    if mp.exists() and not force:
        return f"Map already exists: {mp} (force=True to make a new one). " + topic_map_text(domain)
    heads, n_books = collect_headings(domain)
    if not heads:
        raise RuntimeError(f"No headings in {DOCUMENTS / domain} – does that domain exist?")
    lines = "\n".join(f"{c}× {h}" for h, c in heads)
    system = "You are an experienced editor of technical literature building the table of contents of an encyclopedia. You answer ONLY with valid JSON."
    user = f"""These are the most common chapter titles from {n_books} books in the domain "{domain}" (number = in how many books it appears):

{lines}

Build a KNOWLEDGE MAP for a merged encyclopedia of this domain:
- about {topic_count} topics, grouped into 8–15 sections, ordered from basics to advanced
- one topic = one encyclopedia page (neither as broad as "Python" nor as narrow as a single function)
- merge titles that mean the same (e.g. "lists", "working with lists", "python lists")
- also cover important topics visible in the titles even if they appear in fewer books
- give 3–5 short search queries IN ENGLISH for every topic (keywords, function/module names)

Return JSON of this form (no other text):
{{"domain": "{domain}", "sections": [{{"name": "...", "topics": [{{"id": "short-slug", "name": "Topic name", "description": "one sentence", "queries": ["...", "..."]}}]}}]}}
Names and descriptions: {LANGUAGE}."""
    _log(f"[{domain}] building the topic map from {len(heads)} titles ({n_books} books)")
    data = llm_json(system, user, 16000, 0.2)
    data = _complete_map(domain, data, lines, n_books, topic_count, system)
    seen, n = set(), 0
    for sek in data.get("sections", []):
        for t in sek.get("topics", []):
            sid = _slug(t.get("id") or t.get("name", ""))
            while sid in seen:
                sid += "-2"
            seen.add(sid)
            t["id"] = sid
            t["queries"] = [u for u in t.get("queries", []) if isinstance(u, str) and u.strip()][:6] or [t.get("name", sid)]
            n += 1
            t["order"] = n
    if n == 0:
        raise LLMError("the map has no topics")
    data["created"] = datetime.now().isoformat(timespec="seconds")
    data["source"] = f"{len(heads)} titles from {n_books} books"
    data["books"] = [p.name for p in _book_files(domain)]
    out.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_index(domain)
    _log(f"[{domain}] map: {n} topics -> {mp}")
    return f"✅ Topic map: {n} topics in {len(data.get('sections', []))} sections -> {mp}\nYou can edit it (JSON) before writing the pages.\n\n" + topic_map_text(domain)


def new_topics(domain: str, apply: bool = False) -> str:
    """Books added after the map was made: which new topics they bring and which existing pages are worth refreshing."""
    mp = _domain_dir(domain) / "_topic_map.json"
    data = load_map(domain)
    files = _book_files(domain)
    if data.get("books"):
        known = set(data["books"])
        new = [p for p in files if p.name not in known]
    else:                                             # old map without a book list – by date
        try:
            t0 = datetime.fromisoformat(data.get("created", "")).timestamp()
        except Exception:
            t0 = mp.stat().st_mtime
        new = [p for p in files if max(p.stat().st_mtime, p.stat().st_ctime) > t0]
    if not new:
        if apply and not data.get("books"):
            data["books"] = [p.name for p in files]
            mp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return f"✅ No new books in '{domain}' since the map was made – nothing to do."
    heads, _ = collect_headings(domain, top=500, files=new, min_books=1)
    topics = all_topics(domain)
    lines = "\n".join(f"{c}× {h}" for h, c in heads[:500])
    system = "You are the editor of a technical encyclopedia. You answer ONLY with valid JSON."
    user = f"""The encyclopedia of the domain "{domain}" has these topics (section: topic):
{chr(10).join(f"- {sek}: {t['name']}" for sek, t in topics)}

{len(new)} new books were added:
{chr(10).join("- " + p.stem for p in new[:80])}

Chapter titles of the NEW books (number = in how many new books):
{lines}

Task:
1. "new_topics": topics the new books bring that are NOT covered by existing topics (not even partly). Only if they are really missing –
   an empty list is fine. One topic = one encyclopedia page. For each, 3–5 search queries IN ENGLISH.
2. "refresh": names of EXISTING topics (exactly as written above) that the new books cover substantially (several chapters or a whole part of a book).
Return JSON:
{{"new_topics": [{{"section": "existing or new section", "id": "short-slug", "name": "...", "description": "...", "queries": ["..."], "why": "which books/chapters"}}],
  "refresh": [{{"topic": "...", "why": "..."}}]}}
Names and descriptions: {LANGUAGE}."""
    ans = llm_json(system, user, 8000, 0.2)
    names = {t["name"].lower(): t for _, t in topics}
    new_list = [t for t in ans.get("new_topics", []) if t.get("name") and t["name"].lower() not in names]
    refresh_list = [o for o in ans.get("refresh", []) if str(o.get("topic", "")).lower() in names]
    L = [f"📚 New books in '{domain}' since the map was made: {len(new)}"]
    L += [f"   • {p.stem}" for p in new[:30]] + ([f"   … and {len(new) - 30}"] if len(new) > 30 else [])
    L.append(f"\n🆕 Missing new topics ({len(new_list)}):" if new_list else "\n🆕 New topics: none – the new books are covered by existing topics.")
    for t in new_list:
        L.append(f"   + [{t.get('section', '')}] {t['name']} – {t.get('why', t.get('description', ''))}")
    L.append(f"\n🔄 Existing pages worth refreshing ({len(refresh_list)}):" if refresh_list else "\n🔄 Refresh: not needed.")
    for o in refresh_list:
        t = names[o["topic"].lower()]
        L.append(f"   ~ {t['name']}  ({t['id']}) – {o.get('why', '')}")
    if apply:
        if new_list:
            secs = {sx.get("name", "").lower(): sx for sx in data.get("sections", [])}
            seen = {t["id"] for _, t in topics}
            n = max((t.get("order", 0) for _, t in topics), default=0)
            for t in new_list:
                key = str(t.get("section") or "Other").strip()
                if key.lower() not in secs:
                    secs[key.lower()] = {"name": key, "topics": []}
                    data["sections"].append(secs[key.lower()])
                sid = _slug(t.get("id") or t["name"])
                while sid in seen:
                    sid += "-2"
                seen.add(sid)
                n += 1
                secs[key.lower()]["topics"].append({"id": sid, "name": t["name"], "description": t.get("description", ""),
                                                  "queries": [u for u in t.get("queries", []) if isinstance(u, str)][:6] or [t["name"]],
                                                  "order": n})
        for o in refresh_list:                                   # mark for rewriting
            tid = names[o["topic"].lower()]["id"]
            st = load_state(domain).get(tid, {})
            if st:
                save_state(domain, tid, {**st, "status": "refresh"})
        data["books"] = [p.name for p in files]
        mp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        _write_index(domain)
        L.append(f"\n✅ Map updated, pages to refresh marked. Now run:\n   py knowledge_mcp_server.py --all {domain}"
                 f"\n   (writes only the new topics + those marked for refresh)")
    else:
        L.append(f"\n▶ To apply: py knowledge_mcp_server.py --new-topics {domain} --apply   (then --all {domain})")
    return "\n".join(L)


def _legacy(new: Path, old_name: str, convert) -> None:
    """A file still in the old Serbian format (name or keys) is converted once, when it is read."""
    old = new.with_name(old_name)
    with contextlib.suppress(Exception):
        if not new.exists() and old.exists():
            old.rename(new)
        if new.exists() and convert is not None:
            d = json.loads(new.read_text(encoding="utf-8"))
            c = convert(d)
            if c != d:
                new.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")


def load_map(domain: str) -> dict:
    mp = _domain_dir(domain) / "_topic_map.json"
    _legacy(mp, "_mapa_tema.json", _mig.convert_map if _mig else None)
    if not mp.exists():
        raise RuntimeError(f"No topic map for '{domain}'. First: make_topic_map / --map {domain}")
    return json.loads(mp.read_text(encoding="utf-8"))


def all_topics(domain: str) -> List[Tuple[str, dict]]:
    return [(s.get("name", ""), t) for s in load_map(domain).get("sections", []) for t in s.get("topics", [])]


def find_topic(domain: str, topic_name: str) -> Optional[dict]:
    key = _slug(topic_name)
    topics = [t for _, t in all_topics(domain)]
    for t in topics:
        if t["id"] == key or _slug(t.get("name", "")) == key:
            return t
    cands = [t for t in topics if key in t["id"] or key in _slug(t.get("name", ""))]
    return cands[0] if len(cands) == 1 else None


def topic_map_text(domain: str) -> str:
    st = load_state(domain)
    L = []
    for sek in load_map(domain).get("sections", []):
        L.append(f"\n## {sek.get('name', '')}")
        for t in sek.get("topics", []):
            s = st.get(t["id"], {}).get("status", "")
            mark = {"ok": "✅", "error": "❌"}.get(s, "⬜")
            L.append(f"  {mark} {t['order']:>3}. {t['name']}  ({t['id']})")
    return "\n".join(L)


# ===================================================================
#  State (continue after an interruption)
# ===================================================================

_STATE_LOCK = threading.Lock()


def load_state(domain: str) -> dict:
    p = _domain_dir(domain) / "_state.json"
    _legacy(p, "_stanje.json", _mig.convert_state if _mig else None)
    with contextlib.suppress(Exception):
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def save_state(domain: str, tid: str, info: dict) -> None:
    with _STATE_LOCK:
        st = load_state(domain)
        st[tid] = info
        p = _domain_dir(domain) / "_state.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)


# ===================================================================
#  2-4) SEARCH + DUPLICATES + CONTEXT
# ===================================================================

def _norm_words(t: str) -> List[str]:
    return re.findall(r"[a-z0-9_]+", t.lower())


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / max(1, len(a | b))


def _book_name(fp: str, title: str = "") -> str:
    name = re.split(r"[\\/]", fp)[-1]
    name = re.sub(r"\.md$", "", name).replace("_", " ").strip()
    return (title or "").strip() if title and len(title) > 6 and not title.lower().endswith(".md") else name


_YEAR_RES = [re.compile(r"(?:©|\(c\)|copyright)\s*(?:©\s*)?((?:19|20)\d\d)", re.I),
              re.compile(r"(?:published|first edition|edition)[^\n]{0,40}?((?:19|20)\d\d)", re.I),
              re.compile(r"\b((?:19[89]|20[0-3])\d)\b")]
_EDITION_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)[\s_.-]*(?:ed\b|ed\.|edition)|\b(second|third|fourth|fifth|sixth|seventh)\s+edition",
                         re.I)
_ORD = {"second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7}
_BOOK_META: Dict[str, dict] = {}


def book_meta(fp: str) -> dict:
    """Year and edition of a book, from its file name and the first pages (cached).
    Used to prefer newer books when the sources disagree."""
    if fp in _BOOK_META:
        return _BOOK_META[fp]
    name = re.split(r"[\\/]", fp)[-1]
    head = ""
    with contextlib.suppress(Exception):
        with open(fp, encoding="utf-8", errors="replace") as f:
            head = f.read(30000)
    head = re.sub(r"(?im)^_?(?:source|izvor|code source|notebook):.*$|(?:converted|konvertovano) \d{4}-\d\d-\d\d", " ", head)   # our own date
    name = re.sub(r"[_.]+", " ", name)
    year = 0
    for rx in _YEAR_RES[:2]:
        ys = [int(y) for y in rx.findall(head) if 1980 <= int(y) <= datetime.now().year]
        if ys:
            year = max(ys)
            break
    if not year:
        ys = [int(y) for y in _YEAR_RES[2].findall(name) if 1980 <= int(y) <= datetime.now().year]
        year = max(ys) if ys else 0
    ed = 0
    m = _EDITION_RE.search(name.replace("_", " ")) or _EDITION_RE.search(head[:4000])
    if m:
        ed = int(m.group(1)) if m.group(1) else _ORD.get(m.group(2).lower(), 0)
    _BOOK_META[fp] = {"year": year, "edition": ed}
    return _BOOK_META[fp]


def _meta_label(fp: str) -> str:
    m = book_meta(fp)
    bits = ([str(m["year"])] if m["year"] else []) + ([f"{m['edition']}. ed."] if m["edition"] > 1 else [])
    return f" ({', '.join(bits)})" if bits else ""


_IMG_RE = re.compile(r"!\[([^\]]*)\]\(<?([^)>]+?)>?\)(?:\s*\*[^*\n]{0,220}\*)?")


def _take_figures(text: str, fp: str, figures: List[dict]) -> str:
    """Image links in a passage -> [FIGn: caption] markers; the real files are remembered in `figures`."""
    def sub(m):
        cap, rel = m.group(1).strip(), m.group(2).strip()
        path = (Path(fp).parent / rel)
        if not rel or rel.startswith(("http:", "https:")) or not path.exists():
            return f"(figure: {cap})" if cap else ""
        for f in figures:
            if f["path"] == path:
                return f"[FIG{f['n']}: {cap}]"
        figures.append({"n": len(figures) + 1, "path": path, "caption": cap or path.stem, "fp": fp})
        return f"[FIG{len(figures)}: {cap}]"
    return _IMG_RE.sub(sub, text)


def gather_sources(rag: RagClient, domain: str, topic: dict, budget: int = MAX_SOURCE_CHARS,
                   progress=None) -> Tuple[List[dict], dict]:
    """Returns a list of passages [{book, fp, from, to, text, context}] and statistics."""
    scope = str(DOCUMENTS / domain)
    queries = [topic.get("name", "")] + list(topic.get("queries", []))
    score: Dict[Tuple[str, int], float] = defaultdict(float)
    hit: Dict[Tuple[str, int], dict] = {}
    raw = 0
    for qi, q in enumerate(q for q in queries if q):
        if progress:
            progress(f"search {qi + 1}/{len(queries)}: {q[:40]}")
        try:
            res = rag.query(q, limit=40, scope=scope)
        except RagError as e:
            logger.warning("query '%s': %s", q, e)
            continue
        for rank, r in enumerate(res):
            fp, ci = r.get("filePath", ""), int(r.get("chunkIndex", -1))
            if not fp or ci < 0 or "_Knowledge" in fp:
                continue
            raw += 1
            score[(fp, ci)] += 1.0 / (rank + 3)          # reciprocal-rank fusion over all queries
            hit.setdefault((fp, ci), r)

    # duplicates: same/nearly the same text from different books -> keep the first (best ranked)
    ranked = sorted(score, key=lambda k: -score[k])
    kept: List[Tuple[str, int]] = []
    kept_sets: List[set] = []
    also_in: Dict[Tuple[str, int], set] = defaultdict(set)     # the same content was also found in these books
    dup = 0
    for k in ranked:
        ws = set(_norm_words(hit[k].get("text", "")))
        if len(ws) < 4:
            continue
        j = next((i for i, s in enumerate(kept_sets) if _jaccard(ws, s) >= 0.7), None)
        if j is not None:
            dup += 1
            if k[0] != kept[j][0]:
                old = kept[j]
                nk, no = book_meta(k[0]), book_meta(old[0])
                if (nk["year"] > no["year"] > 0) or (nk["year"] == no["year"] and nk["edition"] > no["edition"]):
                    # the same text: keep the copy from the newer book / later edition
                    kept[j] = k
                    also_in[k] |= also_in.pop(old, set()) | {old[0]}
                else:
                    also_in[old].add(k[0])
            continue
        kept.append(k)
        kept_sets.append(ws)

    # variety: at most MAX_PER_BOOK hits per book, MAX_PASSAGES in total
    per_book: Counter = Counter()
    chosen: List[Tuple[str, int]] = []
    for fp, ci in kept:
        if per_book[fp] >= MAX_PER_BOOK:
            continue
        per_book[fp] += 1
        chosen.append((fp, ci))
        if len(chosen) >= MAX_PASSAGES:
            break

    # context: neighbouring chunks -> whole paragraph; merge overlaps within the same book
    passages: List[dict] = []
    figures: List[dict] = []
    used = 0
    covered: Dict[str, set] = defaultdict(set)
    for n, (fp, ci) in enumerate(chosen, 1):
        if used >= budget:
            break
        if ci in covered[fp]:
            continue
        if progress:
            progress(f"context {n}/{len(chosen)}")
        try:
            neigh = rag.neighbors(fp, ci, before=3, after=6)
        except RagError:
            neigh = [hit[(fp, ci)]]
        neigh = [x for x in neigh if int(x.get("chunkIndex", -1)) not in covered[fp]] or [hit[(fp, ci)]]
        idxs = [int(x.get("chunkIndex", ci)) for x in neigh]
        covered[fp].update(idxs)
        text = " ".join((x.get("text") or "").strip() for x in neigh)
        text = re.sub(r"<!-- (?:page|strana) (\d+) -->", r"[p. \1]", text)
        text = _take_figures(text, fp, figures)
        text = re.sub(r"\s{3,}", "\n", text).strip()
        if len(text) > 4000:
            text = text[:4000] + " …"
        ctx = ""
        sc = hit[(fp, ci)].get("sourceContext")
        if isinstance(sc, dict):
            hp = sc.get("headingPaths") or sc.get("headingPath") or []
            if hp:
                ctx = " > ".join(hp[0] if isinstance(hp[0], list) else hp)[:150]
            pg = sc.get("pageRange") or sc.get("pages")
            if pg:
                ctx += f" (p. {pg})"
        elif isinstance(sc, str):
            ctx = sc[:150]
        passages.append({"fp": fp, "book": _book_name(fp, hit[(fp, ci)].get("fileTitle", "")),
                         "od": min(idxs), "do": max(idxs), "text": text, "context": ctx,
                         "also_in": sorted(also_in.get((fp, ci), set()))[:15]})
        used += len(text)
    stats = {"hits": raw, "unique": len(score), "duplicates": dup, "passages": len(passages),
             "book": len({p["fp"] for p in passages}), "chars": used, "figures": len(figures)}
    if passages:
        passages[0]["figures"] = figures
    return passages, stats


# ===================================================================
#  5) MERGE – one page per topic
# ===================================================================

_EN = LANGUAGE.lower().startswith(("en", "eng"))
_STRUKTURA = ("""# <topic name>
## Summary                (3–5 sentences)
## Key concepts           (list: term – explanation)
## Explanation            (main part, subheadings as needed)
## Code examples          (if the sources have them)
## Common mistakes and tips
## Outdated approaches     (only if older sources teach something that is now deprecated/changed – what, since when, what to use instead)
## Differences between sources   (only if there are any)
## See also               (2–6 related topics ONLY from the given list)""" if _EN else """# <naziv teme>
## Ukratko            (3–5 rečenica)
## Ključni pojmovi    (lista: pojam – objašnjenje)
## Objašnjenje        (glavni deo, podnaslovi po potrebi)
## Primeri koda       (ako ih ima u izvorima)
## Česte greške i saveti
## Zastarelo              (samo ako stariji izvori uče nešto što je danas zastarelo – šta, od kada, šta se koristi umesto toga)
## Razlike između izvora   (samo ako postoje)
## Vidi i             (2–6 srodnih tema SAMO sa datog spiska)""")
_SOURCES = "Sources" if _EN else "Izvori"

SYSTEM_PAGE = f"""You are an editor who writes ONE merged, accurate encyclopedia page from passages of SEVERAL books.
Rules:
- Use ONLY information from the given passages. Do not invent anything. If something is missing, do not fill it in from memory.
- Merge what several books repeat into one explanation (that is the goal – no repetition).
- After every important claim give the source(s) in square brackets, e.g. [K3] or [K1, K7].
  When a passage says "also in: ...", cite those books too – a claim confirmed in several books is more reliable.
- Every book is labelled with its year/edition when known. When sources disagree, the NEWEST source and the current
  version of the language/tool win. Never present a deprecated or outdated approach (e.g. Python 2 syntax, removed
  functions, old library APIs) as the recommended way – mention it only under "Outdated approaches", with what to use instead.
- If the sources differ or contradict each other in other ways, say so clearly.
- Passages may contain figures as [FIGn: caption]. If a figure really helps to understand the topic, put the marker
  [FIGn] alone on its own line where it belongs (at most 3 figures; none if they do not help). Do not invent figures.
- Take code examples from the sources (the best, cleanest); fix obvious OCR errors in code only if you are sure.
- Every ```python example must be STANDALONE and RUNNABLE (Python 3): all imports, every class/exception/function
  it uses defined, and at the end a short demonstration that prints the result. No input(), network, file deletion or GUI windows.
  Code that cannot do that (e.g. a Django/Flask server, GUI) goes into a ```text block or is clearly marked as a fragment.
- Language: {LANGUAGE}.
- Format: Markdown. No introductory phrases like "Here is the page".
Structure:
{_STRUKTURA}"""


def _format_sources(passages: List[dict]) -> Tuple[str, List[Tuple[str, str]]]:
    books: Dict[str, int] = {}
    names: Dict[str, str] = {}
    for p in passages:
        books.setdefault(p["fp"], len(books) + 1)
        names[p["fp"]] = p["book"]
    for p in passages:
        for fp in p.get("also_in", []):
            books.setdefault(fp, len(books) + 1)
            names.setdefault(fp, _book_name(fp))
    blocks = []
    for p in passages:
        k = books[p["fp"]]
        head = f"[K{k}] {p['book']}{_meta_label(p['fp'])}" + (f" — {p['context']}" if p["context"] else "")
        if p.get("also_in"):
            head += f"  (also in: {', '.join(f'[K{books[fp]}]' for fp in p['also_in'])})"
        blocks.append(f"### {head}\n{p['text']}")
    legend = [(f"K{k}", names[fp] + _meta_label(fp)) for fp, k in books.items()]
    return "\n\n".join(blocks), legend


def _place_figures(page: str, figures: List[dict], out_dir: Path, legend: List[Tuple[str, str]]) -> str:
    """[FIGn] lines written by Qwen -> real image links (relative to the page, the image stays in the book's folder)."""
    by_n = {f["n"]: f for f in figures}
    used = 0

    def sub(m):
        nonlocal used
        f = by_n.get(int(m.group(1)))
        if f is None or used >= 3:
            return ""
        used += 1
        rel = os.path.relpath(f["path"], out_dir).replace("\\", "/")
        cap = re.sub(r"[\[\]]", "", f["caption"])
        return f"![{cap}](<{rel}>)\n*{cap}*"
    page = re.sub(r"^[ \t]*\[FIG(\d+)(?::[^\]\n]*)?\][ \t]*$", sub, page, flags=re.M)
    return re.sub(r"\[FIG\d+(?::[^\]\n]*)?\]", "", page)                 # markers inside sentences: dropped


def consolidate_topic(domain: str, topic_name: str, force: bool = False, rag: Optional[RagClient] = None,
                      progress=None) -> str:
    topic = find_topic(domain, topic_name)
    if topic is None:
        raise RuntimeError(f"Topic '{topic_name}' not found in the map '{domain}' (or several matches). See: show_topic_map")
    st = load_state(domain).get(topic["id"], {})
    if st.get("status") == "ok" and not force and Path(st.get("file", "")).exists():
        return f"⏭ Already done: {st['file']} (force=True to redo)"
    own = rag is None
    t0 = time.time()
    try:
        if own:
            if progress:
                progress("starting the RAG search")
            rag = RagClient()
        passages, stats = gather_sources(rag, domain, topic, progress=progress)
        if not passages:
            raise RuntimeError("no passages for this topic in the RAG database (check the queries in the map)")
        src_text, legend = _format_sources(passages)
        others = [t["name"] for _, t in all_topics(domain) if t["id"] != topic["id"]]
        user = (f"TOPIC: {topic['name']}\nDESCRIPTION: {topic.get('description', '')}\nDOMAIN: {domain}\n\n"
                f"LIST OF OTHER TOPICS (for 'See also'): {', '.join(others[:150])}\n\n"
                f"PASSAGES FROM {stats['book']} BOOKS:\n\n{src_text}")
        if progress:
            progress(f"Qwen is writing the page ({stats['passages']} passages from {stats['book']} books)")
        try:
            page = llm_chat(SYSTEM_PAGE, user)
        except LLMError as e:
            if re.search(r"context|too long|maximum.*length|tokens", str(e), re.I) and len(passages) > 4:
                passages = passages[: len(passages) // 2]
                _log(f"[{domain}] {topic['id']}: too long for the server – halving the sources")
                src_text, legend = _format_sources(passages)
                user = user.split("PASSAGES FROM")[0] + f"PASSAGES:\n\n{src_text}"
                page = llm_chat(SYSTEM_PAGE, user)
            else:
                raise
        if len(page) < 200:
            raise LLMError(f"model answer too short: {page[:200]!r}")

        out_dir = _domain_dir(domain)
        out_dir.mkdir(parents=True, exist_ok=True)
        page = _place_figures(page, passages[0].get("figures", []) if passages else [], out_dir, legend)
        fname = out_dir / f"{topic['order']:03d}_{topic['id']}.md"
        front = (f"---\ntopic: {topic['name']}\ndomain: {domain}\nid: {topic['id']}\n"
                 f"date: {datetime.now():%Y-%m-%d}\nmodel: {llm_model()}\n"
                 f"source_books: {stats['book']}\npassages: {stats['passages']}\n"
                 f"duplicates_removed: {stats['duplicates']}\n---\n\n")
        sources_md = f"\n\n## {_SOURCES}\n\n" + "\n".join(f"- **[{k}]** {name}" for k, name in legend) + "\n"
        fname.write_text(front + page.strip() + sources_md, encoding="utf-8")
        code_info = ""
        if CODE_TEST:
            if progress:
                progress("running the code examples")
            with contextlib.suppress(Exception):
                code_info = check_topic_file(fname)
        rag_info = ""
        if AUTO_RAG:
            with contextlib.suppress(Exception):
                rag_info = rag.ingest(fname)
        dur = round(time.time() - t0, 1)
        save_state(domain, topic["id"], {"status": "ok", "file": str(fname), "date": datetime.now().isoformat(timespec="seconds"),
                                         "seconds": dur, **stats, "rag": rag_info, "code": code_info})
        _log(f"[{domain}] OK {topic['id']}: {stats['book']} books, {stats['passages']} passages, "
             f"{stats['duplicates']} duplicates removed, {dur}s, RAG {rag_info or '-'}")
        _write_index(domain)
        return (f"✅ {topic['name']} -> {fname}\n   {stats['book']} books · {stats['passages']} passages · "
                f"{stats['duplicates']} duplicates removed · {dur}s · RAG: {rag_info or 'not added'}"
                + (f"\n   code: {code_info}" if code_info else ""))
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        if st.get("status") == "ok" and Path(st.get("file", "")).exists():
            save_state(domain, topic["id"], {**st, "last_error": err})   # the old good page stays valid
        else:
            save_state(domain, topic["id"], {"status": "error", "error": err,
                                             "date": datetime.now().isoformat(timespec="seconds")})
        _log(f"[{domain}] ERROR {topic['id']}: {type(e).__name__}: {e}")
        raise
    finally:
        if own and rag is not None:
            rag.close()


# ===================================================================
#  6) CODE TEST – the examples on a page really run
# ===================================================================

CODE_TEST = _env("KNOWLEDGE_CODE_TEST", "ZNANJE_PROVERA_KODA", "1") != "0"
CODE_DOCKER = _env("KNOWLEDGE_CODE_DOCKER", "ZNANJE_KOD_DOCKER", "0") == "1"
CODE_TIMEOUT = int(_env("KNOWLEDGE_CODE_TIMEOUT", "ZNANJE_KOD_TIMEOUT", "30" if CODE_DOCKER else "15"))
CODE_DOCKER_IMAGE = _env("KNOWLEDGE_CODE_DOCKER_IMAGE", "ZNANJE_KOD_DOCKER_IMAGE", "knowledge-code")
# in Docker (no network, files in RAM that vanish) more is allowed – only what would hang or wait for the user is skipped
_RIZIK_DOCKER = re.compile(r"\binput\s*\(|\.mainloop\s*\(|app\.run\s*\(|uvicorn\.run|runserver|serve_forever|"
                           r"\bpyautogui\b|\bselenium\b|webdriver|plt\.show\s*\(\s*block\s*=\s*True")
_FENCE_PY = re.compile(r"```python[^\n]*\n(.*?)```(?:\n<!-- (?:code|kod): [^>]*-->)?", re.S)
_RIZIK = re.compile(r"\binput\s*\(|\bos\.(remove|unlink|rmdir|removedirs|system|popen|kill)\b|shutil\.(rmtree|move)|"
                    r"\bsubprocess\b|\bsocket\b|\brequests\.|urllib\.request|\burlopen\b|http\.client|smtplib|ftplib|"
                    r"\bselenium\b|webdriver|\bpyautogui\b|\.mainloop\s*\(|pygame\.display|app\.run\s*\(|uvicorn\.run|"
                    r"runserver|serve_forever|\bctypes\b|winreg|__import__\(\s*['\"]os|open\([^)]*['\"][wa]b?\+?['\"]")
_STDLIB = set(getattr(sys, "stdlib_module_names", ()))


def _missing_modules(code: str) -> List[str]:
    import importlib.util
    mods = set(re.findall(r"^\s*import\s+([\w.]+)", code, re.M)) | set(re.findall(r"^\s*from\s+([\w.]+)\s+import", code, re.M))
    out = []
    for m in sorted(mods):
        top = m.split(".")[0]
        if top in _STDLIB or top == "__future__":
            continue
        try:
            if importlib.util.find_spec(top) is None:
                out.append(top)
        except Exception:
            out.append(top)
    return out


def _undefined_names(code: str) -> List[str]:
    """Names that are used but never defined (rough static check – catches e.g. an undefined exception)."""
    import ast, builtins
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    bound = set(dir(builtins)) | {"__name__", "__file__", "__doc__"}
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(n.name)
        elif isinstance(n, ast.arg):
            bound.add(n.arg)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            bound.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                if a.name == "*":
                    return []
                bound.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.ExceptHandler) and n.name:
            bound.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            bound.update(n.names)
        elif hasattr(ast, "MatchAs") and isinstance(n, ast.MatchAs) and n.name:
            bound.add(n.name)
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    return sorted(used - bound)


_IMAGE_CHECKED = False


def _ensure_image() -> None:
    """The image built before the English rename is called znanje-kod: tag it as knowledge-code once (nothing rebuilt)."""
    global _IMAGE_CHECKED
    if _IMAGE_CHECKED:
        return
    _IMAGE_CHECKED = True
    import subprocess as _sp
    with contextlib.suppress(Exception):
        if _sp.run(["docker", "image", "inspect", CODE_DOCKER_IMAGE], capture_output=True, timeout=10).returncode != 0 \
                and CODE_DOCKER_IMAGE == "knowledge-code" \
                and _sp.run(["docker", "image", "inspect", "znanje-kod"], capture_output=True, timeout=10).returncode == 0:
            _sp.run(["docker", "tag", "znanje-kod", "knowledge-code"], capture_output=True, timeout=20)


def _run_docker(code: str) -> Tuple[str, str]:
    """Runs an example in a fresh container: no network, read-only, /tmp in RAM, 1 GB / 1 CPU, removed afterwards."""
    import subprocess as _sp, uuid
    _ensure_image()
    if _RIZIK_DOCKER.search(code):
        return "skipped", "server / GUI / input – does not finish by itself"
    name = f"knowledge-code-{uuid.uuid4().hex[:10]}"
    cmd = ["docker", "run", "--rm", "-i", "--name", name, "--network", "none", "--read-only",
           "--tmpfs", "/tmp:rw,exec,size=256m", "--memory", "1g", "--cpus", "1", "--pids-limit", "128",
           "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "-w", "/tmp",
           CODE_DOCKER_IMAGE, "timeout", str(CODE_TIMEOUT), "python", "-X", "utf8", "-"]
    try:
        r = _sp.run(cmd, input=code, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=CODE_TIMEOUT + 20)
    except _sp.TimeoutExpired:
        with contextlib.suppress(Exception):
            _sp.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
        return "error", f"time limit exceeded ({CODE_TIMEOUT}s)"
    except FileNotFoundError:
        return "skipped", "docker not found (KNOWLEDGE_CODE_DOCKER=1 but Docker is not installed / not on PATH)"
    err = [l for l in r.stderr.strip().splitlines() if l.strip()]
    last = err[-1] if err else ""
    low = r.stderr.lower()
    if r.returncode == 125 or "unable to find image" in low or any(x in low for x in (
            "docker daemon", "docker api", "error during connect", "cannot connect to the docker", "pipe/docker")):
        return "skipped", "Docker is not running or the knowledge-code image is missing: " + last[:150]
    if r.returncode == 124:
        return "error", f"time limit exceeded ({CODE_TIMEOUT}s)"
    if r.returncode == 0:
        und = _undefined_names(code)
        if und:
            return "error", "NameError (not executed, but not defined): " + ", ".join(und)
        return "ok", (r.stdout.strip().splitlines() or [""])[-1][:120]
    if re.search(r"URLError|ConnectionError|ConnectError|Name or service not known|Temporary failure in name resolution|"
                 r"Network is unreachable|getaddrinfo failed|Could not fetch URL|No matching distribution|"
                 r"CalledProcessError: Command .*pip.*install", r.stderr):
        return "skipped", "needs the internet (the container has no network)"
    m = re.search(r"ModuleNotFoundError: No module named '([\w.]+)'", r.stderr)
    if m:
        return "skipped", f"missing package: {m.group(1)}"
    return "error", (last or f"exit code {r.returncode}")[:300]


def run_snippet(code: str) -> Tuple[str, str]:
    """('ok'|'error'|'skipped', message). Runs in a temporary folder, isolated, with a time limit."""
    import subprocess as _sp, tempfile
    if re.search(r"^\s*>>> ", code, re.M):
        return "skipped", "REPL session"
    if CODE_DOCKER:
        return _run_docker(code)
    if _RIZIK.search(code):
        return "skipped", "network / files / GUI / input – not run automatically"
    miss = _missing_modules(code)
    if miss:
        return "skipped", "missing package: " + ", ".join(miss)
    with tempfile.TemporaryDirectory(prefix="knowledge_code_") as td:
        f = Path(td) / "example.py"
        f.write_text(code, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG")}
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        try:
            r = _sp.run([sys.executable, "-I", "-X", "utf8", str(f)], cwd=td, env=env, capture_output=True,
                        text=True, encoding="utf-8", errors="replace", timeout=CODE_TIMEOUT)
        except _sp.TimeoutExpired:
            return "error", f"time limit exceeded ({CODE_TIMEOUT}s)"
        if r.returncode == 0:
            und = _undefined_names(code)
            if und:
                return "error", "NameError (not executed, but not defined): " + ", ".join(und)
            return "ok", (r.stdout.strip().splitlines() or [""])[-1][:120]
        err = [l for l in r.stderr.strip().splitlines() if l.strip()]
        return "error", (err[-1] if err else f"exit code {r.returncode}")[:300]


_FIX_SYSTEM = """You fix a Python example from an encyclopedia page so that it runs as a standalone Python 3 script.
Rules: keep the same technique, names and idea; change as little as possible; add missing imports, define missing
names (exceptions, helper functions, sample data), and add a short demonstration at the end that prints the result.
No input(), no network, no file deletion, no GUI windows, must finish in a few seconds.
Answer with ONLY the code in one ```python block."""


def check_page_code(text: str, fix: bool = True) -> Tuple[str, Dict[str, int]]:
    """Runs every ```python block; broken ones go to Qwen for a fix (up to 2 attempts). Returns (text, statistics)."""
    st: Counter = Counter()
    out, pos = [], 0
    sec = re.search(r"^## (Code examples|Primeri koda)[^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    lo, hi = (sec.start(2), sec.end(2)) if sec else (len(text), len(text))
    for m in _FENCE_PY.finditer(text):
        if not (lo <= m.start() < hi):
            continue
        code = m.group(1)
        out.append(text[pos:m.start()])
        status, msg = run_snippet(code)
        tag = status
        if status == "error" and fix:
            cur, last = code, msg
            for _ in range(2):
                try:
                    ans = llm_chat(_FIX_SYSTEM, f"ERROR when running:\n{last}\n\nCODE:\n```python\n{cur}```", max_tokens=3000, temperature=0.1)
                except Exception:
                    break
                mm = re.search(r"```(?:python)?\n(.*?)```", ans, re.S)
                if not mm:
                    break
                cur = mm.group(1)
                s2, m2 = run_snippet(cur)
                if s2 == "ok":
                    code, status, msg, tag = cur, "ok", m2, "fixed"
                    break
                if s2 == "skipped":
                    break
                last = m2
        if tag == "error" and re.search(r"FileNotFoundError|No such file|No file '", msg):
            tag, msg = "skipped", "needs an input file that is not part of the example"
        st[tag] += 1
        note = {"ok": "ok – ran", "fixed": "ok – ran after a fix",
                "skipped": f"not run ({msg})", "error": f"ERROR: {msg}"}[tag]
        if not code.endswith("\n"):
            code += "\n"
        out.append(f"```python\n{code}```\n<!-- code: {note.replace('--', '- -')} -->")
        pos = m.end()
    out.append(text[pos:])
    return "".join(out), dict(st)


def _code_summary(st: Dict[str, int]) -> str:
    n = sum(st.values())
    good = st.get("ok", 0) + st.get("fixed", 0)
    return f"{good}/{n} run" + (f", {st['fixed']} fixed" if st.get("fixed") else "") + \
           (f", {st['skipped']} not run" if st.get("skipped") else "") + \
           (f", {st['error']} fail" if st.get("error") else "")


def check_topic_file(fname: Path, fix: bool = True) -> str:
    t = fname.read_text(encoding="utf-8")
    t2, st = check_page_code(t, fix)
    if not st:
        return "no python examples"
    summ = _code_summary(st)
    t2 = re.sub(r"^(?:code_check|kod_provera): .*\n", "", t2, flags=re.M)
    if t2.startswith("---\n"):
        t2 = t2.replace("\n---\n", f"\ncode_check: {summ}\n---\n", 1)
    fname.write_text(t2, encoding="utf-8")
    return summ


def check_code_cli(domain: str, topic_name: str = "") -> str:
    st = load_state(domain)
    L = []
    target = find_topic(domain, topic_name) if topic_name else None
    if topic_name and target is None:
        return f"Topic '{topic_name}' not found."
    for _, t in all_topics(domain):
        if target is not None and t["id"] != target["id"]:
            continue
        info = st.get(t["id"], {})
        f = Path(info.get("file", ""))
        if info.get("status") != "ok" or not f.exists():
            continue
        r = check_topic_file(f)
        save_state(domain, t["id"], {**info, "code": r})
        L.append(r)
        print(f"  {t['name']}: {r}", flush=True)
    if not L:
        return "No finished topics to check."
    return f"Done: {len(L)} topics checked" + (" (in the Docker container)" if CODE_DOCKER else " (locally, without Docker)")


def _write_index(domain: str) -> None:
    with contextlib.suppress(Exception):
        st = load_state(domain)
        data = load_map(domain)
        L = [f"# {domain} – merged knowledge", "",
             f"_Map: {data.get('source', '')} · updated {datetime.now():%Y-%m-%d %H:%M}_", ""]
        done = 0
        for sek in data.get("sections", []):
            L += [f"## {sek.get('name', '')}", ""]
            for t in sek.get("topics", []):
                s = st.get(t["id"], {})
                if s.get("status") == "ok":
                    done += 1
                    L.append(f"- [{t['name']}]({Path(s['file']).name}) – {t.get('description', '')} "
                             f"_({s.get('book', '?')} books)_")
                else:
                    L.append(f"- {t['name']} – _not written yet_")
            L.append("")
        L.insert(3, f"**Done: {done} / {sum(len(s.get('topics', [])) for s in data.get('sections', []))} topics**\n")
        (_domain_dir(domain) / "000_Index.md").write_text("\n".join(L), encoding="utf-8")


def status_text(domain: str) -> str:
    topics = all_topics(domain)
    st = load_state(domain)
    ok = [t for _, t in topics if st.get(t["id"], {}).get("status") == "ok"]
    bad = [t for _, t in topics if st.get(t["id"], {}).get("status") == "error"]
    secs = [st[t["id"]].get("seconds", 0) for t in ok]
    avg = sum(secs) / len(secs) if secs else 0
    left = len(topics) - len(ok)
    L = [f"📚 {domain}: {len(ok)}/{len(topics)} topics written · {len(bad)} with errors · left {left}"]
    if avg:
        L.append(f"   average {avg:.0f}s per topic → remaining ~{avg * left / 60:.0f} min")
    if ok:
        L.append(f"   books per topic on average: {sum(st[t['id']].get('book', 0) for t in ok) / len(ok):.1f}, "
                 f"duplicates removed in total: {sum(st[t['id']].get('duplicates', 0) for t in ok)}")
    for t in bad[:10]:
        L.append(f"   ❌ {t['name']}: {st[t['id']].get('error', '')[:150]}")
    L.append(f"   📂 {_domain_dir(domain)}  (index: 000_Index.md)")
    return "\n".join(L)


# ===================================================================
#  Background job (so Jan does not time out)
# ===================================================================

class Job:
    def __init__(self):
        self.thread: Optional[threading.Thread] = None
        self.label = ""
        self.detail = ""
        self.done = 0
        self.total = 0
        self.started = 0.0
        self.report = ""
        self.stop = False

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self, label: str, fn) -> str:
        if self.running():
            return f"⏳ Already running: {self.label}. Ask knowledge_status()."
        self.label, self.detail, self.done, self.total, self.report, self.stop = label, "", 0, 0, "", False
        self.started = time.time()

        def run():
            with contextlib.redirect_stdout(sys.stderr):
                try:
                    self.report = fn(self)
                except Exception as e:
                    self.report = f"❌ {type(e).__name__}: {e}"
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        return f"🚀 Started: {label}. Progress: knowledge_status()."

    def status(self) -> str:
        if self.running():
            el = (time.time() - self.started) / 60
            prog = f" {self.done}/{self.total}" if self.total else ""
            return f"⏳ {self.label}{prog} ({el:.1f} min)\n   {self.detail}"
        return self.report or "💤 Nothing is running."


JOB = Job()


def run_all(domain: str, force: bool = False, limit: int = 0, job: Optional[Job] = None, echo=None) -> str:
    topics = [t for _, t in all_topics(domain)]
    st = load_state(domain)
    todo = [t for t in topics if force or st.get(t["id"], {}).get("status") != "ok"]
    if limit:
        todo = todo[:limit]
    if not todo:
        return f"✅ All topics in '{domain}' are already written. " + status_text(domain)
    if job:
        job.total = len(todo)
    rag = RagClient()
    ok = bad = fails_in_row = 0
    try:
        for n, t in enumerate(todo, 1):
            if job and job.stop:
                break
            set_detail = (lambda d, n=n, t=t: setattr(job, "detail", f"[{n}/{len(todo)}] {t['name']}: {d}")) if job else None
            if echo:
                echo(f"[{n}/{len(todo)}] {t['name']}")
            try:
                msg = consolidate_topic(domain, t["id"], force=True, rag=rag, progress=set_detail)
                ok += 1
                fails_in_row = 0
                if echo:
                    echo("      " + msg.splitlines()[-1].strip())
            except LLMError as e:
                bad += 1
                fails_in_row += 1
                if echo:
                    echo(f"      ❌ {e}")
                if fails_in_row >= 3:
                    _log(f"[{domain}] 3 model errors in a row – stopping (LLM server?)")
                    break
            except RagError as e:
                bad += 1
                if echo:
                    echo(f"      ❌ RAG: {e}")
                rag.close()
                rag = RagClient()           # restart the RAG process and continue
            except Exception as e:
                bad += 1
                if echo:
                    echo(f"      ❌ {type(e).__name__}: {e}")
            if job:
                job.done = n
    finally:
        rag.close()
    return f"Done: ✅ {ok}  ❌ {bad}\n" + status_text(domain)


# ===================================================================
#  Environment check
# ===================================================================

def check_env() -> str:
    L = ["=" * 60, "  🔍 KNOWLEDGE – CHECK", "=" * 60,
         f"  MCP SDK:     {'✅ ' + MCP_FLAVOR if MCPServerClass else '❌ pip install mcp'}",
         f"  Documents:   {'✅' if DOCUMENTS.exists() else '❌'} {DOCUMENTS}",
         f"  Domains:     {', '.join(sorted(p.name for p in DOCUMENTS.iterdir() if p.is_dir() and not p.name.startswith('_'))) if DOCUMENTS.exists() else '-'}",
         f"  RAG database:{'✅' if RAG_DB_PATH.exists() else '❌'} {RAG_DB_PATH}",
         f"  npx:         {'✅ ' + str(_find_npx()) if (RAG_CMD or _find_npx()) else '❌ see GUIDE 2.3'}"]
    t0 = time.time()
    try:
        rag = RagClient()
        try:
            r = rag.query("python list comprehension", limit=3)
            L.append(f"  RAG search:  ✅ {len(r)} results ({time.time() - t0:.1f}s, incl. start-up)")
        finally:
            rag.close()
    except Exception as e:
        L.append(f"  RAG search:  ❌ {e}")
    L.append(f"  Qwen server: {LLM_API_URL}")
    try:
        t0 = time.time()
        ans = llm_chat("Answer briefly.", "Reply with the single word: OK", max_tokens=20)
        L.append(f"  Qwen:        ✅ model {llm_model()} answers ({time.time() - t0:.1f}s): {ans[:30]!r}")
    except Exception as e:
        L.append(f"  Qwen:        ❌ {e}")
    L.append(f"  Output:      {KNOWLEDGE_DIR}")
    L.append(f"  Language:    {LANGUAGE}")
    L.append("=" * 60)
    return "\n".join(L)


# ===================================================================
#  MCP server
# ===================================================================

def create_mcp_server():
    if MCPServerClass is None:
        return None
    mcp = MCPServerClass("knowledge-mcp", instructions=(
        "Merges the knowledge of hundreds of books in the RAG database into one encyclopedia per domain (e.g. Python). "
        "Order: make_topic_map -> write_topic (try one) -> write_all_topics. Long jobs run in the background – "
        "follow knowledge_status. Finished pages are in Documents/_Knowledge/<domain>/ and automatically in RAG."))

    @mcp.tool()
    def check_knowledge_environment() -> str:
        """Check: RAG database and search, LLM server, folders."""
        return check_env()

    @mcp.tool()
    def make_topic_map(domain: str = "Python", topic_count: int = 100, force: bool = False) -> str:
        """Builds the topic map (table of contents) of a domain from the chapter titles of all books. In the background."""
        return JOB.start(f"topic map {domain}", lambda job: build_topic_map(domain, topic_count, force))

    @mcp.tool()
    def show_topic_map(domain: str = "Python") -> str:
        """Shows the topic map with status (✅ done, ⬜ waiting, ❌ error)."""
        return topic_map_text(domain)

    @mcp.tool()
    def write_topic(domain: str, topic_name: str, force: bool = False) -> str:
        """Writes one topic (id or name) as one page. In the background, usually 1–3 min."""
        return JOB.start(f"topic {topic_name}", lambda job: consolidate_topic(
            domain, topic_name, force, progress=lambda d: setattr(job, "detail", d)))

    @mcp.tool()
    def write_all_topics(domain: str = "Python", force: bool = False, limit: int = 0) -> str:
        """Writes all (or the first `limit`) unfinished topics of a domain. In the background, continues where it stopped."""
        return JOB.start(f"writing {domain}", lambda job: run_all(domain, force, limit, job=job))

    @mcp.tool()
    def knowledge_status(domain: str = "") -> str:
        """Progress of the running job; with domain=... also the overall status of that domain."""
        s = JOB.status()
        if domain:
            with contextlib.suppress(Exception):
                s += "\n\n" + status_text(domain)
        return s

    @mcp.tool()
    def stop_knowledge_job() -> str:
        """Stops after the topic that is being written."""
        JOB.stop = True
        return "🛑 Stopping after the current topic." if JOB.running() else "Nothing is running."

    @mcp.tool()
    def read_topic(domain: str, topic_name: str) -> str:
        """Returns the text of a written topic page."""
        t = find_topic(domain, topic_name)
        if not t:
            return f"Topic '{topic_name}' not found."
        f = load_state(domain).get(t["id"], {}).get("file")
        return Path(f).read_text(encoding="utf-8") if f and Path(f).exists() else f"'{t['name']}' is not written yet."

    @mcp.tool()
    def probe_search(domain: str, query_text: str) -> str:
        """Search only (no Qwen): which books and passages would go into a topic for this query."""
        return probe(domain, query_text)

    return mcp


def probe(domain: str, query_text: str) -> str:
    rag = RagClient()
    try:
        ps, stats = gather_sources(rag, domain, {"name": query_text, "queries": []}, budget=20000)
    finally:
        rag.close()
    L = [f"🔎 '{query_text}' u {domain}: {stats}"]
    for p in ps:
        L.append(f"  • {p['book'][:60]}  [chunk {p['od']}-{p['do']}]  {p['text'][:120]!r}")
    return "\n".join(L)


# ===================================================================
#  CLI
# ===================================================================

def _arg_after(args: List[str], flag: str, n: int = 1) -> List[str]:
    i = args.index(flag)
    vals = args[i + 1:i + 1 + n]
    if len(vals) < n or any(v.startswith("--") for v in vals):
        print(f"❌ {flag} needs {n} argument(s)")
        sys.exit(1)
    return vals


def _cli(args: List[str]) -> None:
    try:
        _cli_inner(args)
    except (RuntimeError, LLMError, RagError) as e:
        print(f"❌ {e}")
        sys.exit(1)


OLD_FLAGS = {"--mapa": "--map", "--teme": "--topics", "--tema": "--topic", "--sve": "--all", "--proveri-kod": "--test-code",
             "--nove-teme": "--new-topics", "--dodaj": "--apply"}


def _cli_inner(args: List[str]) -> None:
    args = [OLD_FLAGS.get(a, a) for a in args]
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    force = "--force" in args
    prog = lambda d: print(f"\r   {d[:100]:<100}", end="", file=sys.stderr, flush=True)
    if "--check" in args:
        print(check_env())
    elif "--map" in args:
        (domain,) = _arg_after(args, "--map")
        n = int(_arg_after(args, "--topics")[0]) if "--topics" in args else 100
        print(build_topic_map(domain, n, force))
    elif "--probe" in args:
        domain, query_text = _arg_after(args, "--probe", 2)
        print(probe(domain, query_text))
    elif "--topic" in args:
        domain, topic_name = _arg_after(args, "--topic", 2)
        r = consolidate_topic(domain, topic_name, force, progress=prog)
        print(file=sys.stderr)
        print(r)
    elif "--all" in args:
        (domain,) = _arg_after(args, "--all")
        lim = int(_arg_after(args, "--limit")[0]) if "--limit" in args else 0
        try:
            print(run_all(domain, force, lim, echo=lambda s: print(s, flush=True)))
        except KeyboardInterrupt:
            print("\n🛑 Interrupted – finished topics are kept, the next run continues.")
    elif "--test-code" in args:
        rest = _arg_after(args, "--test-code", 2) if len(args) > args.index("--test-code") + 2 and not args[args.index("--test-code") + 2].startswith("--") else _arg_after(args, "--test-code")
        print(check_code_cli(*rest))
    elif "--docker-test" in args:
        global CODE_DOCKER
        CODE_DOCKER = True
        for title, code_var in [("basic", "print(sum(range(10)))"),
                           ("packages", "import numpy, pandas, sklearn, flask, matplotlib\nprint(numpy.__version__, pandas.__version__)"),
                           ("writing a file", "open('x.txt','w').write('ok'); print(open('x.txt').read())"),
                           ("network (must: no network)", "import urllib.request\nurllib.request.urlopen('http://example.com', timeout=3)")]:
            t0 = time.time()
            st, msg = run_snippet(code_var)
            print(f"  {title:<24} {st:<11} {msg[:90]}  ({time.time() - t0:.1f}s)")
    elif "--update" in args:
        (domain,) = _arg_after(args, "--update")
        print(new_topics(domain, True), flush=True)
        print("\n=== Writing the new and refreshed topics ===", flush=True)
        try:
            print(run_all(domain, False, 0, echo=lambda s: print(s, flush=True)))
        except KeyboardInterrupt:
            print("\n🛑 Interrupted – finished topics are kept, the next run continues.")
    elif "--new-topics" in args:
        (domain,) = _arg_after(args, "--new-topics")
        print(new_topics(domain, "--apply" in args))
    elif "--status" in args:
        (domain,) = _arg_after(args, "--status")
        print(status_text(domain))
        print(topic_map_text(domain))
    else:
        print(__doc__)


CLI_FLAGS = {"--check", "--update", "--map", "--probe", "--topic", "--all", "--status", "--test-code", "--docker-test", "--new-topics", "--help", "-h"}


def main() -> None:
    args = [OLD_FLAGS.get(a, a) for a in sys.argv[1:]]
    if any(a in CLI_FLAGS for a in args):
        _cli(args)
        return
    server = create_mcp_server()
    if server is None:
        logger.error("MCP SDK is not installed: \"%s\" -m pip install mcp", sys.executable)
        sys.exit(1)
    logger.info("knowledge-mcp start (%s) | %s | LLM %s", MCP_FLAVOR, DOCUMENTS, LLM_API_URL)
    server.run()


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):        # Windows pipes/files are cp1252: never crash on emoji
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    main()
