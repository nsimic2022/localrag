#!/usr/bin/env python3
"""
destileria.py – DESTILERIA: distils ALL books of a domain into one knowledge base without repetition.

Unlike the encyclopedia (topic map → best 40 passages per topic), Destileria reads EVERY part of EVERY book:

  1 EXTRACT   every chunk of every book → Qwen lists the knowledge items in it (command, option, function,
              concept, tip …), each with a question, a short answer and an example. Chunks that are (almost)
              the same text as an already read chunk are skipped – books repeat each other a lot.
  2 MERGE     the same item from many books → ONE item; new details/variants are merged in, newer books win,
              every item counts how many books confirm it.
  + REVIEW    Qwen checks every merged item against its own knowledge – it only FLAGS doubts (with a suggested
              correction) for review.md, it never changes an item by itself.
  3 VERIFY    every example is really run in a throw-away Docker container (bash: Ubuntu with sample files,
              python: the knowledge-code image) – the real output is stored.
  4 DOCS      for every command: its own `--help` (in the container) is compared with the items – options no
              book mentions are added, marked "from the documentation".
  5 COVERAGE  every chunk has a status (extracted / duplicate / no knowledge); a random sample of read chunks is
              checked again: "is everything from this text in the knowledge base?" – what was missed is added.
  6 LINKS     items are connected: requires / alternative_to / replaced_by / part_of / see_also
  7 WRITE     sections + topics → clean pages in LEARNING ORDER (prerequisites first) + 000_Index.md + map.md
  8 CARDS     one card per item (question → answer + example as a picture + real output) → Anki package

  py destileria.py --run Linux            all steps; resumable – Ctrl+C any time, the next run continues
  py destileria.py --status Linux
  py destileria.py --step extract|merge|review|verify|docs|coverage|links|write|cards Linux     one step only
  py destileria.py --run Forex --books 1         the NEXT book only → review → wait for your decision
  py destileria.py --approve Forex               the batch is good: go on (its items go into the cards)
  py destileria.py --undo Forex                  take the batch back (then change profile/rules and run it again)
  py destileria.py --run Forex --sample 200      try it: read only 200 new chunks, then all other steps
  py destileria.py --run Forex --profile trading  choose the profile (remembered for the domain)
  py destileria.py --profiles             list profiles and which domain uses which
  py destileria.py --new-domain Medicine --new-profile   a new knowledge area: folders + a profile drafted by the LLM
  py destileria.py --new-domain History --profile general   … or with an existing profile
  py destileria.py --build-image          Docker image for bash examples (destileria-bash)

PROFILES (app\\profiles\\*.md): one per kind of domain – tech, trading, fitness, philosophy, psychology, general.
A profile says which kinds of items exist, what the extractor asks the text, extra rules per role, what a good example
is, and whether examples are run in Docker (tech only). Chosen automatically by the folder name of the domain.

Roles and rules for the LLM (EXTRACTOR, MERGER, REVIEWER, LINKER, TESTER, AUDITOR) are in destileria_rules.md
(all domains) + the profile file – edit them to change how knowledge is chosen and written. The EXTRACTOR always sees what the base already has, so it only writes what is
new: same fact → "confirmed" (+1 book), extra detail → added to that item, otherwise a new item.

Everything is in Documents\\_Destileria\\<domain>\\ : items.json (the knowledge base), ledger.jsonl (status of every
chunk), pages\\, _cards\\, Linux_destileria.apkg, review.md (what needs your decision), map.md, profile.json.
Settings (env): DISTILL_PARALLEL (8 Qwen calls at once), DISTILL_LANGUAGE (English), DISTILL_AUDIT_PCT (5),
DISTILL_CHUNK_CHARS (3500), DISTILL_BASH_IMAGE (destileria-bash).
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import contextlib
import hashlib
import heapq
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import knowledge_mcp_server as K  # noqa: E402  (Qwen client, paths, book year/edition)

MCP = Path(__file__).resolve().parent
DOCS = K.DOCUMENTS
PARALLEL = int(os.environ.get("DISTILL_PARALLEL", "8"))
LANGUAGE = os.environ.get("DISTILL_LANGUAGE", "English")
AUDIT_PCT = float(os.environ.get("DISTILL_AUDIT_PCT", "5"))
CHUNK_CHARS = int(os.environ.get("DISTILL_CHUNK_CHARS", "3500"))
BASH_IMAGE = os.environ.get("DISTILL_BASH_IMAGE", "destileria-bash")
PY_IMAGE = K.CODE_DOCKER_IMAGE
RUN_TIMEOUT = 15
DUP_SHARE = 0.7            # chunk counts as a duplicate when 70 % of its fingerprint is in ONE already read chunk
SKETCH = 64

_lock = threading.RLock()
RULES_FILE = MCP / "destileria_rules.md"           # distilling: books → one knowledge base
CARD_RULES_FILE = MCP / "card_rules.md"            # flash cards: knowledge base → small Anki cards
PROFILES_DIR = MCP / "profiles"
PROFILE_ORDER = ["tech", "trading", "fitness", "philosophy", "psychology", "general"]
SAMPLE = 0                 # --sample N: read only N new chunks in this run (a quick trial)
BOOKS_LIMIT = 0            # --books N: read only the next N books in this run (a batch you review before going on)
GLEAN = os.environ.get("DISTILL_GLEAN", "1") != "0"     # second look at every chunk: "what did you miss?"
KIND_ALIASES = {"psych": "psychology", "definition": "term", "formula": "calculation", "calc": "calculation",
                "stat": "concept", "statistic": "concept", "data": "concept", "tool": "concept", "example": "concept",
                "tips": "tip", "opt": "option", "cmd": "command", "func": "function", "method": "function"}


def _sections(text: str) -> Dict[str, str]:
    return dict((m.group(1).strip().upper(), m.group(2).strip())
                for m in re.finditer(r"^## (.+?)\n(.*?)(?=^## |\Z)", text, re.S | re.M))


def list_profiles() -> List[str]:
    names = [p.stem for p in PROFILES_DIR.glob("*.md") if p.stem.lower() != "readme"] if PROFILES_DIR.exists() else []
    return sorted(names, key=lambda n: (PROFILE_ORDER.index(n) if n in PROFILE_ORDER else 99, n))


def load_profile(name: str) -> dict:
    f = PROFILES_DIR / f"{name}.md"
    t = f.read_text(encoding="utf-8") if f.exists() else ""
    sec = _sections(t)
    settings = {}
    for ln in sec.get("SETTINGS", "").splitlines():
        m = re.match(r"^\s*([a-z_]+)\s*:\s*(.*)$", ln)
        if m:
            settings[m.group(1)] = re.sub(r"\s+#.*$", "", m.group(2)).strip()
    title = (re.search(r"^# (.+)$", t, re.M) or [None, name])[1]
    return {"name": name, "title": title.strip(), "settings": settings, "sections": sec,
            "kinds": [k.strip() for k in settings.get("kinds", "").split(",") if k.strip()]
            or ["term", "concept", "fact", "principle", "method", "procedure", "tip", "warning"],
            "match": [k.strip().lower() for k in settings.get("match", "").split(",") if k.strip()]}


def _name_words(name: str) -> List[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    return [w for w in re.split(r"[^A-Za-z0-9]+", s.lower()) if w]


def match_profile(domain: str) -> str:
    """Profile chosen by the folder name: most matching words wins, ties go to the earlier profile."""
    words = set(_name_words(domain)) | {re.sub(r"[^a-z0-9]", "", domain.lower())}      # "DevOps" → dev, ops, devops
    best, score = "general", 0
    for n in list_profiles():
        m = set(load_profile(n)["match"])
        sc = sum(1 for w in words if w in m)
        if sc > score:
            best, score = n, sc
    return best


def profile_for(domain: str, override: str = "") -> str:
    f = root(domain) / "profile.json"
    if override:
        if override not in list_profiles():
            raise SystemExit(f"❌ unknown profile '{override}' – known: {', '.join(list_profiles())}")
        _atomic_write(f, json.dumps({"profile": override}))
        return override
    with contextlib.suppress(Exception):
        saved = json.loads(f.read_text(encoding="utf-8")).get("profile", "")
        if saved in list_profiles():
            return saved
    return match_profile(domain)


P = load_profile("tech")               # the profile of the domain being distilled (set by use_profile)


def use_profile(name: str) -> dict:
    global P, _KIND_ORDER
    P = load_profile(name)
    _KIND_ORDER = {k: i for i, k in enumerate(P["kinds"])}
    return P


def rules(role: str) -> str:
    """Rules for one role. Distilling roles: destileria_rules.md + the profile's headings.
    Card roles (CARDMAKER, CARDCHECK): card_rules.md + the profile's "## CARDS" section."""
    role = role.upper()
    cards = role in ("CARDMAKER", "CARDCHECK")
    try:
        g = _sections((CARD_RULES_FILE if cards else RULES_FILE).read_text(encoding="utf-8"))
    except Exception:
        g = {}
    p = P["sections"]
    if cards:
        parts = [g.get("RULES", ""), g.get(f"ROLE: {role}", ""), p.get("CARDS", "") if role == "CARDMAKER" else ""]
    else:
        parts = [g.get("RULES", ""), p.get("RULES", ""), g.get(f"ROLE: {role}", ""), p.get(f"ROLE: {role}", "")]
    return "\n\n".join(x for x in parts if x).strip()


def say(*a):
    print(*a, flush=True)


def status_line(text: str) -> None:
    w = 118
    t = "   " + str(text).replace("\n", " ")
    print("\r" + (t[:w - 1] + "…" if len(t) > w else t.ljust(w)), end="", file=sys.stderr, flush=True)


def root(domain: str) -> Path:
    return DOCS / "_Destileria" / domain


def _atomic_write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".part")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


# ===================================================================
#  State: items.json (knowledge base) + ledger.jsonl (every chunk)
# ===================================================================

class State:
    def __init__(self, domain: str):
        self.domain = domain
        self.dir = root(domain)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.items_f = self.dir / "items.json"
        self.ledger_f = self.dir / "ledger.jsonl"
        self.items: Dict[str, dict] = {}
        self.ledger: Dict[str, dict] = {}
        if self.items_f.exists():
            self.items = json.loads(self.items_f.read_text(encoding="utf-8"))
        if self.ledger_f.exists():
            for ln in self.ledger_f.read_text(encoding="utf-8").splitlines():
                with contextlib.suppress(Exception):
                    r = json.loads(ln)
                    self.ledger[r["id"]] = r
        self.aliases_f = self.dir / "aliases.json"          # merged duplicate keys → the key that was kept
        self.aliases: Dict[str, str] = json.loads(self.aliases_f.read_text(encoding="utf-8")) if self.aliases_f.exists() else {}
        self.topic_count: Counter = Counter(it["topic"] for it in self.items.values())
        self.topic_canon: Dict[str, str] = {}
        for t, _ in self.topic_count.most_common():
            self.topic_canon.setdefault(t.strip().lower(), t)
        for it in self.items.values():                     # "candlestick patterns" = "Candlestick Patterns"
            it["topic"] = self.topic_canon.get(it["topic"].strip().lower(), it["topic"])
        self.topic_count = Counter(it["topic"] for it in self.items.values())
        self._dirty = 0

    def resolve(self, key: str) -> str:
        k = norm_key(key)
        for _ in range(5):
            if k in self.aliases:
                k = self.aliases[k]
        return k

    def mark(self, rec: dict) -> None:
        with _lock:
            self.ledger[rec["id"]] = rec
            with self.ledger_f.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def save(self, force: bool = False) -> None:
        with _lock:
            self._dirty += 1
            if force or self._dirty >= 20:
                _atomic_write(self.items_f, json.dumps(self.items, ensure_ascii=False, indent=0))
                if self.aliases:
                    _atomic_write(self.aliases_f, json.dumps(self.aliases, ensure_ascii=False, indent=0))
                self._dirty = 0


# ===================================================================
#  Books -> chunks
# ===================================================================

def books(domain: str) -> List[Path]:
    fs = [p for p in (DOCS / domain).rglob("*.md") if not any(x.startswith("_") for x in p.relative_to(DOCS).parts)]
    # newest first: the newest book's wording becomes the base, older books only add what is missing
    return sorted(fs, key=lambda p: (-K.book_meta(str(p))["year"], -K.book_meta(str(p))["edition"], -p.stat().st_size))


PAGE_RE = re.compile(r"^\s*(?:<!-- (?:page|strana) (\d+) -->|--- PAGE (\d+)(?: \(OCR\))? ---)\s*$")
PAGE_OF: Dict[str, int] = {}          # chunk id -> book page where the chunk starts (PDF books only)


def chunks_of(p: Path) -> List[dict]:
    t = p.read_text(encoding="utf-8", errors="replace")
    t = re.sub(r"<!--(?!\s*(?:page|strana) \d+\s*-->).*?-->", "", t, flags=re.S)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"(figure: \1)", t)
    lines, pages, page = t.splitlines(), [], 0
    for k, ln in enumerate(lines):                 # page markers -> page numbers (the comment itself becomes "")
        m = PAGE_RE.match(ln)
        if m:
            page = int(m.group(1) or m.group(2))
            if ln.lstrip().startswith("<!--"):
                lines[k] = ""
        pages.append(page)
    parts, cur, size, head, start = [], [], 0, "", 0
    in_code = False
    for k, ln in enumerate(lines):
        if ln.strip().startswith("```"):
            in_code = not in_code
        if not in_code and re.match(r"#{1,3} \S", ln):
            if size > CHUNK_CHARS * 0.35:
                parts.append((head, "\n".join(cur), start))
                cur, size = [], 0
            head = ln.lstrip("# ").strip()[:120]
        if not cur:
            start = pages[k]
        cur.append(ln)
        size += len(ln) + 1
        if size >= CHUNK_CHARS and not in_code:
            parts.append((head, "\n".join(cur), start))
            cur, size = [], 0
    if cur:
        parts.append((head, "\n".join(cur), start))
    rel = str(p.relative_to(DOCS)).replace("\\", "/")
    out = []
    for i, (h, txt, pg) in enumerate(parts):
        if len(re.findall(r"\w+", txt)) < 40:
            continue
        cid = hashlib.sha1(f"{rel}#{i}".encode()).hexdigest()[:16]
        if pg:
            PAGE_OF[cid] = pg
        out.append({"id": cid, "book": rel, "n": i, "heading": h, "text": txt.strip(), "page": pg or None})
    return out


def _src(book: str, year: int, cid: str) -> dict:
    d = {"book": book, "year": year, "chunk": cid}
    if PAGE_OF.get(cid):
        d["page"] = PAGE_OF[cid]
    return d


def sources_line(it: dict, n: int = 3) -> str:
    """'Book A p. 12 · Book B p. 40 · +3 more' – where an item was found, for checking it in the book."""
    seen, out = set(), []
    for s in it.get("sources", []):
        b = s.get("book", "")
        if b in seen or it.get("origin") == "docs":
            continue
        seen.add(b)
        name = re.sub(r"[_]+", " ", Path(b).stem)[:60]
        pg = s.get("page") or PAGE_OF.get(s.get("chunk", ""))
        out.append(name + (f" p. {pg}" if pg else ""))
    more = len(seen) - n
    return " · ".join(out[:n]) + (f" · +{more} more" if more > 0 else "")


def sketch(text: str) -> List[int]:
    words = re.findall(r"[a-z0-9_\-]{2,}", text.lower())
    hs = {zlib.crc32(" ".join(words[i:i + 5]).encode()) for i in range(0, max(1, len(words) - 4))}
    return heapq.nsmallest(SKETCH, hs)


class DupIndex:
    """Bottom-k fingerprints of every chunk already read → is a new chunk (almost) the same text?"""

    def __init__(self):
        self.inv: Dict[int, List[str]] = defaultdict(list)
        self.size: Dict[str, int] = {}

    def add(self, cid: str, sk: List[int]) -> None:
        self.size[cid] = len(sk)
        for h in sk:
            self.inv[h].append(cid)

    def dup_of(self, sk: List[int]) -> Optional[str]:
        if len(sk) < 12:
            return None
        cnt: Counter = Counter()
        for h in sk:
            for c in self.inv.get(h, ()):
                cnt[c] += 1
        if not cnt:
            return None
        c, n = cnt.most_common(1)[0]
        return c if n >= DUP_SHARE * len(sk) else None


# ===================================================================
#  1 EXTRACT
# ===================================================================

def _extract_system(domain: str) -> str:
    st_ = P["settings"]
    return f"""ROLE: EXTRACTOR for a knowledge base about "{domain}" ({P['title']}).
{rules("EXTRACTOR")}

You distil books about "{domain}" into atomic knowledge items for flash cards.
While reading, ask: {st_.get('questions') or 'Which knowledge does the text teach, exactly, and with which limits?'}

Rules:
- Only what the text really says. Do not add knowledge from elsewhere.
- List ALL the knowledge in the text, not only its main point – a dense page usually holds 5–15 items.
- One piece of knowledge per item.
- topic: reuse one of the EXISTING TOPICS (given with the text) when it fits; a new topic only for a new subject.
- key (English, lower case, canonical, used to merge the same item from different books): {st_.get('keys') or '"concept: <name>"'}
- kind: {" | ".join(P["kinds"])}
- topic: short English topic name (a chapter-sized subject, Title Case).
- question: a direct flash-card question that tests understanding.
- answer: short and exact, max 50 words, in {LANGUAGE}. Names, code and formulas stay as they are.
- example: {st_.get('example') or 'a short concrete example from the text, as {"lang": "text", "code": "…"}'};
  use <placeholders> for values the reader chooses. null if the text has none.
- outdated: true if the text itself says this is old/deprecated (then say what replaces it in the answer).
- Skip: stories, marketing, the book's own setup, exercises without the answer, tables of contents.
You also get ALREADY IN THE BASE: items with their key and current answer.
- same knowledge already there → do not repeat it, put its key into "confirms"
- adds a detail to an existing item → an item with "adds_to": "<that key>" and only the addition in "answer"
- not there yet → a new item
Answer ONLY with JSON: {{"items": [{{"key": "…", "kind": "…", "topic": "…", "question": "…", "answer": "…",
"example": {{"lang": "…", "code": "…"}}, "outdated": false, "adds_to": null}}], "confirms": ["…"], "no_knowledge": false}}
If the text teaches nothing reusable: {{"items": [], "confirms": [], "no_knowledge": true}}"""


class KeyIndex:
    """Word index of the items already in the base – to show the EXTRACTOR what it already has."""

    def __init__(self, st: "State"):
        self.st = st
        self.inv: Dict[str, set] = defaultdict(set)
        for k, it in st.items.items():
            self.add(k, it)

    def add(self, key: str, it: dict) -> None:
        for w in _words(key + " " + it.get("question", "")):
            if len(self.inv[w]) < 400:
                self.inv[w].add(key)

    def related(self, text: str, n: int = 80, chars: int = 7000) -> str:
        cnt: Counter = Counter()
        ws = _words(text)
        with _lock:
            for w in ws:
                for k in self.inv.get(w, ()):
                    cnt[k] += 1
            out, size = [], 0
            for k, _ in cnt.most_common(n * 3):
                it = self.st.items.get(k)
                if not it:
                    continue
                line = f"- {k}: {it['answer'][:160]}"
                if size + len(line) > chars or len(out) >= n:
                    break
                out.append(line)
                size += len(line)
        return "\n".join(out) or "(nothing yet)"


def confirm(st: "State", key: str, book: str, year: int, cid: str) -> bool:
    """The same knowledge found in another book: only count the source."""
    k = st.resolve(key)
    with _lock:
        it = st.items.get(k)
        if not it:
            return False
        if all(s["book"] != book for s in it["sources"]) and len(it["sources"]) < 400:
            it["sources"].append(_src(book, year, cid))
        return True


def norm_key(k: str) -> str:
    k = re.sub(r"\s+", " ", str(k or "").strip().lower()).strip(" .:;,")
    return k[:120]


def _words(t: str) -> set:
    return set(re.findall(r"[a-z0-9_\-]{3,}", (t or "").lower()))


def _kind(k: str) -> str:
    k = str(k or "").strip().lower().replace(" ", "_")
    if k in P["kinds"]:
        return k
    a = KIND_ALIASES.get(k, "")
    return a if a in P["kinds"] else ("concept" if "concept" in P["kinds"] else P["kinds"][0])


def _topic(st: State, t: str) -> str:
    t = re.sub(r"\s+", " ", str(t or "General")).strip()[:80] or "General"
    return st.topic_canon.setdefault(t.lower(), t)


def add_item(st: State, it: dict, book: str, year: int, cid: str, origin: str = "books") -> Optional[str]:
    if it.get("adds_to") and st.resolve(it["adds_to"]) in st.items:
        it = dict(it, key=st.resolve(it["adds_to"]))   # an addition to an existing item → merged in the MERGE step
    key = st.resolve(it.get("key"))
    q, a = str(it.get("question") or "").strip(), str(it.get("answer") or "").strip()
    if not key or not a:
        return None
    ex = it.get("example") if isinstance(it.get("example"), dict) else None
    if ex and not str(ex.get("code") or "").strip():
        ex = None
    with _lock:
        cur = st.items.get(key)
        if cur is None:
            topic = _topic(st, it.get("topic"))
            st.topic_count[topic] += 1
            st.items[key] = {
                "key": key, "kind": _kind(it.get("kind")), "topic": topic,
                "question": q, "answer": a, "examples": [ex] if ex else [], "outdated": bool(it.get("outdated")),
                "sources": [_src(book, year, cid)], "variants": [], "origin": origin,
                "merged": 0, "verify": [], "flags": [],
            }
            return key
        if all(s["book"] != book for s in cur["sources"]):
            cur["sources"].append(_src(book, year, cid))
        elif len(cur["sources"]) < 400:
            cur["sources"].append(_src(book, year, cid))
        # different wording that may add something -> kept for the MERGE step (Qwen combines them)
        if a and len(_words(a) - _words(cur["answer"]) - _words(" ".join(v["answer"] for v in cur["variants"]))) >= 3:
            if len(cur["variants"]) < 12:
                cur["variants"].append({"answer": a, "question": q, "year": year, "book": book})
        if ex and len(cur["examples"]) < 6:
            code = re.sub(r"\s+", " ", ex["code"]).strip()
            if all(re.sub(r"\s+", " ", e["code"]).strip() != code for e in cur["examples"]):
                cur["examples"].append(ex)
        if it.get("outdated"):
            cur["outdated"] = True
        return key


def step_extract(st: State) -> None:
    domain = st.domain
    bl = books(domain)
    say(f"📚 {domain}: {len(bl)} books · newest first · {PARALLEL} Qwen calls at once")
    dup = DupIndex()
    todo: List[dict] = []
    total, n_dup = 0, 0
    already = sum(1 for r in st.ledger.values() if r["status"] != "error")
    this_run = set(batch_books(st))
    for bi, p in enumerate(bl, 1):
        status_line(f"[{bi}/{len(bl)}] reading {p.name}")
        meta = K.book_meta(str(p))
        for c in chunks_of(p):
            total += 1
            sk = sketch(c["text"])
            done = st.ledger.get(c["id"])
            if done and done["status"] != "error":
                if done["status"] in ("extracted", "confirmed", "no_knowledge"):
                    dup.add(c["id"], sk)
                continue
            if this_run and c["book"] not in this_run:
                continue                    # a later batch reads this book
            d = dup.dup_of(sk)
            if d:
                st.mark({"id": c["id"], "book": c["book"], "n": c["n"], "status": "duplicate", "dup_of": d})
                n_dup += 1
                continue
            dup.add(c["id"], sk)            # counted as read now, so later copies of it are skipped
            c["year"] = meta["year"]
            todo.append(c)
    print(file=sys.stderr)
    say(f"   {total} chunks · done in earlier runs {already} · repeated text skipped now {n_dup} · to read now: {len(todo)}")
    if SAMPLE and len(todo) > SAMPLE:
        # a trial: spread the sample over all books (every k-th chunk), the rest is read by a later run
        k = len(todo) / SAMPLE
        todo = [todo[int(i * k)] for i in range(SAMPLE)]
        say(f"   🧪 sample run: reading {len(todo)} chunks spread over all books (the rest in a later run without --sample)")
    if not todo:
        credit_duplicates(st)
        return
    system = _extract_system(domain)
    kidx = KeyIndex(st)
    t0, n_ok, n_err, fails = time.time(), 0, 0, 0
    stop = False

    glean_sys = audit_system()
    gleaned = Counter()

    def work(c):
        have = kidx.related(c["text"])
        with _lock:
            topics = ", ".join(t for t, _ in st.topic_count.most_common(80)) or "(none yet)"
        data = K.llm_json(system, f"ALREADY IN THE BASE (related items):\n{have}\n\nEXISTING TOPICS: {topics}\n\n"
                                  f"BOOK: {Path(c['book']).stem}\nSECTION: {c['heading']}\n\nTEXT:\n{c['text']}", max_tokens=6000)
        items = data.get("items", []) if isinstance(data, dict) else []
        if GLEAN and items:
            # second look: the same text + what was just taken from it → only what is still missing
            got = [str(x.get("key")) for x in items if isinstance(x, dict)]
            near = [ln[2:].split(":", 1)[0] for ln in have.splitlines() if ln.startswith("- ")]
            with contextlib.suppress(Exception):
                more = K.llm_json(glean_sys, "KEYS ALREADY IN THE BASE:\n" + ", ".join(got + near[:120]) +
                                  f"\n\nEXISTING TOPICS: {topics}\n\nTEXT:\n{c['text']}", max_tokens=5000)
                extra = [x for x in (more.get("items", []) if isinstance(more, dict) else []) if isinstance(x, dict)]
                data["items"] = items + extra
                with _lock:
                    gleaned["items"] += len(extra)
        return c, data

    with ThreadPoolExecutor(PARALLEL) as ex:
        futs = {}
        it = iter(todo)

        def submit_next():
            with contextlib.suppress(StopIteration):
                c = next(it)
                futs[ex.submit(work, c)] = c
        for _ in range(PARALLEL * 2):
            submit_next()
        while futs and not stop:
            for f in as_completed(list(futs)):
                c = futs.pop(f)
                try:
                    _, data = f.result()
                    items = data.get("items", []) if isinstance(data, dict) else []
                    keys = [k for k in (add_item(st, x, c["book"], c["year"], c["id"]) for x in items if isinstance(x, dict)) if k]
                    for k in keys:
                        kidx.add(k, st.items[k])
                    conf = [k for k in (data.get("confirms", []) if isinstance(data, dict) else [])
                            if isinstance(k, str) and confirm(st, k, c["book"], c["year"], c["id"])]
                    status = "extracted" if keys else ("confirmed" if conf else "no_knowledge")
                    st.mark({"id": c["id"], "book": c["book"], "n": c["n"], "status": status, "items": keys,
                             "confirms": [norm_key(k) for k in conf]})
                    st.save()
                    n_ok += 1
                    fails = 0
                except Exception as e:
                    n_err += 1
                    fails += 1
                    st.mark({"id": c["id"], "book": c["book"], "n": c["n"], "status": "error", "error": str(e)[:200]})
                    if fails >= 8:
                        say(f"\n🛑 8 LLM errors in a row ({e}) – is the LLM server reachable? Stopping; the next run continues.")
                        stop = True
                done = n_ok + n_err
                rate = done / max(time.time() - t0, 1)
                status_line(f"[{done}/{len(todo)}] extract · {len(st.items)} items so far · {rate * 60:.0f} chunks/min · "
                            f"~{(len(todo) - done) / max(rate, 1e-6) / 3600:.1f} h left · {Path(c['book']).stem[:40]}")
                if stop:
                    break
                submit_next()
                break
    print(file=sys.stderr)
    credit_duplicates(st)
    st.save(True)
    say(f"   ✅ extract: {n_ok} chunks read, {n_err} errors (they are retried next run) · {len(st.items)} items"
        + (f" · {gleaned['items']} found by the second look" if GLEAN else ""))


def credit_duplicates(st: State) -> None:
    """Text that repeats an already read part in ANOTHER book confirms the same items (+1 book each)."""
    n = 0
    for r in list(st.ledger.values()):
        if r["status"] != "duplicate" or r.get("credited"):
            continue
        src = st.ledger.get(r.get("dup_of", ""))
        if not src or src["status"] not in ("extracted", "confirmed"):
            continue
        year = K.book_meta(str(DOCS / r["book"]))["year"]
        for k in list(src.get("items", [])) + list(src.get("confirms", [])):
            if confirm(st, k, r["book"], year, r["id"]):
                n += 1
        st.mark(dict(r, credited=True))
    if n:
        say(f"   +{n} confirmations from repeated text in other books")


# ===================================================================
#  2 MERGE – variants of the same item -> one exact answer
# ===================================================================

def merge_system() -> str:
    return f"""ROLE: MERGER.
{rules("MERGER")}

You merge several descriptions of ONE knowledge item (from different books) into one flash card.
Keep every real detail that any description adds (extra option meaning, limitation, variant), drop repetition.
If descriptions disagree, the NEWER book (higher year) wins; if it is a real conflict, describe it in "conflict".
Answer in {LANGUAGE}, max 70 words, exact and practical. Code/command names unchanged.
Answer ONLY with JSON: {{"question": "…", "answer": "…", "outdated_note": "" , "conflict": ""}}"""


def step_merge(st: State) -> None:
    todo = [it for it in st.items.values() if it["variants"] and it.get("merged", 0) != len(it["variants"])]
    say(f"🔗 merge: {len(todo)} items have new variants from other books")
    if not todo:
        return
    t0 = time.time()
    system = merge_system()

    def work(it):
        v = "\n".join(f"- ({x.get('year') or '?'}) {x['answer']}" for x in it["variants"])
        newest = max([s.get("year") or 0 for s in it["sources"]] or [0])
        return it, K.llm_json(system, f"ITEM: {it['key']}\nCURRENT ({newest or '?'}): Q: {it['question']}\nA: {it['answer']}\n"
                                            f"OTHER BOOKS:\n{v}", max_tokens=1200)
    done = 0
    with ThreadPoolExecutor(PARALLEL) as ex:
        for f in as_completed([ex.submit(work, it) for it in todo]):
            done += 1
            with contextlib.suppress(Exception):
                it, r = f.result()
                with _lock:
                    if r.get("answer"):
                        it["answer"] = str(r["answer"]).strip()
                    if r.get("question"):
                        it["question"] = str(r["question"]).strip()
                    if r.get("outdated_note"):
                        it["outdated"] = True
                        it["outdated_note"] = str(r["outdated_note"])[:300]
                    if r.get("conflict"):
                        it["conflict"] = str(r["conflict"])[:400]
                        if "conflict" not in it["flags"]:
                            it["flags"].append("conflict")
                    it["merged"] = len(it["variants"])
                st.save()
            status_line(f"[{done}/{len(todo)}] merge · {done / max(time.time() - t0, 1) * 60:.0f}/min")
    print(file=sys.stderr)
    st.save(True)
    say(f"   ✅ merged {done} items")


# ===================================================================
#  REVIEW – Qwen checks every item against its own knowledge (flags, never rewrites)
# ===================================================================

def review_system() -> str:
    return f"""ROLE: REVIEWER.
{rules("REVIEWER")}

verdict "off_topic" = the item is not knowledge about this domain (e.g. general programming setup in a trading book).
Answer ONLY with JSON: {{"checks": [{{"key": "…", "verdict": "ok|wrong|outdated|incomplete|unsure|off_topic",
"problem": "…", "correction": "…"}}]}}  (one entry per item; problem/correction empty when ok)"""


def _item_sig(it: dict) -> str:
    return hashlib.sha1((it["answer"] + "|".join(e["code"] for e in it["examples"][:2])).encode()).hexdigest()[:12]


def step_review(st: State) -> None:
    todo = [it for it in st.items.values() if it.get("review", {}).get("sig") != _item_sig(it)]
    say(f"🧐 review: {len(todo)} items to check against the model's own knowledge (it flags, it does not rewrite)")
    if not todo:
        return
    batches = [todo[i:i + 15] for i in range(0, len(todo), 15)]
    system = review_system()

    def work(b):
        txt = "\n\n".join(f"KEY: {it['key']}\nQ: {it['question']}\nA: {it['answer']}"
                           + (f"\nEXAMPLE ({it['examples'][0].get('lang', '')}):\n{it['examples'][0]['code']}" if it["examples"] else "")
                           for it in b)
        return b, K.llm_json(system, f"DOMAIN: {st.domain}\n\nITEMS:\n{txt}", max_tokens=5000)
    t0, n, bad = time.time(), 0, 0
    with ThreadPoolExecutor(PARALLEL) as ex:
        for f in as_completed([ex.submit(work, b) for b in batches]):
            with contextlib.suppress(Exception):
                b, data = f.result()
                res = {norm_key(c.get("key")): c for c in (data.get("checks", []) if isinstance(data, dict) else [])
                       if isinstance(c, dict)}
                with _lock:
                    for it in b:
                        c = res.get(it["key"])
                        if not c:
                            continue
                        v = str(c.get("verdict", "unsure")).lower()
                        it["review"] = {"sig": _item_sig(it), "verdict": v, "problem": str(c.get("problem", ""))[:400],
                                        "correction": str(c.get("correction", ""))[:600]}
                        it["flags"] = [x for x in it["flags"] if x not in ("doubt", "off_topic")]
                        if v in ("wrong", "outdated", "incomplete"):
                            it["flags"].append("doubt")
                            bad += 1
                        elif v == "off_topic":
                            it["flags"].append("off_topic")
                st.save()
            n += 1
            status_line(f"[{n}/{len(batches)}] review · doubts {bad} · {n * 15 / max(time.time() - t0, 1) * 60:.0f} items/min")
    print(file=sys.stderr)
    st.save(True)
    say(f"   ✅ review: {bad} items the model doubts → review.md (with its correction)")


# ===================================================================
#  3 VERIFY – run the examples in throw-away containers
# ===================================================================

_PLACE = {"folder": "docs", "dir": "docs", "directory": "docs", "path": "docs", "file": "notes.txt", "filename": "notes.txt",
          "file1": "file1.txt", "file2": "file2.txt", "source": "notes.txt", "src": "notes.txt", "destination": "copy.txt",
          "dest": "copy.txt", "target": "copy.txt", "pattern": "ERROR", "text": "hello", "string": "hello",
          "user": "root", "username": "root", "group": "root", "n": "5", "number": "5", "num": "5", "pid": "1",
          "archive": "backup.tar.gz", "logfile": "logs/app.log", "log": "logs/app.log", "script": "script.sh",
          "name": "demo", "newname": "renamed.txt", "word": "ERROR", "csv": "data.csv", "file.txt": "notes.txt",
          # git sample repository in /work (see fixture.sh)
          "url": "/srv/remote.git", "repo_url": "/srv/remote.git", "remote_url": "/srv/remote.git", "copied_url": "/srv/remote.git",
          "remote": "origin", "branch": "feature", "branch_name": "feature", "new_branch": "newbranch", "commit": "HEAD~1",
          "commit_hash": "HEAD~1", "hash": "HEAD~1", "tag": "v1.0", "file_name": "notes.txt", "message": "my change",
          "email": "demo@example.com", "repo_name": "origin"}
_BASH_LANGS = {"bash", "sh", "shell", "console", "zsh", "terminal"}


def _docker_ok() -> bool:
    with contextlib.suppress(Exception):
        return subprocess.run(["docker", "info"], capture_output=True, timeout=15).returncode == 0
    return False


def _image_ok(img: str) -> bool:
    with contextlib.suppress(Exception):
        return subprocess.run(["docker", "image", "inspect", img], capture_output=True, timeout=15).returncode == 0
    return False


def _fill_placeholders(code: str) -> Tuple[Optional[str], List[str]]:
    unknown = []

    def sub(m):
        k = m.group(1).strip().lower().replace(" ", "_").replace("-", "_")
        if k in _PLACE:
            return _PLACE[k]
        unknown.append(m.group(0))
        return m.group(0)
    out = re.sub(r"<([A-Za-z][\w .\-]{0,24})>", sub, code)
    return (None if unknown else out), unknown


def tester_system() -> str:
    return f"""ROLE: TESTER.
{rules("TESTER")}

Answer ONLY with JSON: {{"case": "needs_setup" | "example_wrong",
"setup": "shell commands run BEFORE the example (needs_setup)", "values": {{"<placeholder>": "value"}},
"problem": "what is wrong (example_wrong)", "fixed": "corrected example (example_wrong)"}}"""


def run_bash(code: str, setup: str = "", values: Optional[dict] = None) -> Tuple[str, str]:
    if values:
        for k, v in values.items():
            code = code.replace(k if k.startswith("<") else f"<{k}>", str(v))
    if setup:
        code = f"{{ {setup.strip()} ; }} >/dev/null 2>&1\n{code}"
    code = "\n".join(l[2:] if l.startswith("$ ") else l for l in code.splitlines() if not re.match(r"^\s*#\s*output", l, re.I))
    if re.search(r"\b(curl|wget|ssh|scp|ping|apt(-get)?\s+install|yum|dnf|pip install|git clone|nc |telnet)\b", code):
        return "skipped", "needs the network (the container has none)"
    if re.search(r"\b(systemctl|journalctl|reboot|shutdown|mount|fdisk|mkfs|modprobe|iptables|ufw|crontab -e|vi |vim |nano |less |more |top$|htop)\b", code):
        return "skipped", "needs a full system / interactive terminal"
    filled, unknown = _fill_placeholders(code)
    if filled is None:
        return "skipped", "placeholders without a sample value: " + ", ".join(sorted(set(unknown)))[:120]
    name = f"destileria-{uuid.uuid4().hex[:10]}"
    cmd = ["docker", "run", "--rm", "-i", "--name", name, "--network", "none", "--memory", "512m", "--cpus", "1",
           "--pids-limit", "128", BASH_IMAGE, "bash", "-c",
           f"/opt/fixture.sh >/dev/null 2>&1; cd /work; timeout {RUN_TIMEOUT} bash -s"]
    try:
        r = subprocess.run(cmd, input=filled, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=RUN_TIMEOUT + 30)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(Exception):
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
        return "error", "time limit"
    out = (r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip()
    if r.returncode == 125:
        return "skipped", "docker: " + r.stderr.strip()[-150:]
    if r.returncode == 127 or "command not found" in r.stderr:
        return "skipped", "tool not installed in the container: " + r.stderr.strip()[-120:]
    if r.returncode == 124:
        return "error", "time limit"
    if r.returncode == 0:
        return "ok", out[:1500]
    return "error", out[-400:] or f"exit code {r.returncode}"


def run_python(code: str) -> Tuple[str, str]:
    if re.search(r"^\s*>>> ", code, re.M):
        code = "\n".join(l[4:] for l in code.splitlines() if l.startswith((">>> ", "... ")))
    if re.search(r"\binput\s*\(|requests\.|urllib\.request|socket\.|tkinter|flask|django", code):
        return "skipped", "input / network / GUI / server"
    name = f"destileria-{uuid.uuid4().hex[:10]}"
    cmd = ["docker", "run", "--rm", "-i", "--name", name, "--network", "none", "--read-only",
           "--tmpfs", "/tmp:rw,exec,size=256m", "--memory", "1g", "--cpus", "1", "--pids-limit", "128",
           "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "-w", "/tmp",
           PY_IMAGE, "timeout", str(RUN_TIMEOUT), "python", "-X", "utf8", "-"]
    try:
        r = subprocess.run(cmd, input=code, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=RUN_TIMEOUT + 30)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(Exception):
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
        return "error", "time limit"
    if r.returncode == 125:
        return "skipped", "docker: " + r.stderr.strip()[-150:]
    if r.returncode == 0:
        return "ok", r.stdout.strip()[:1500]
    m = re.search(r"ModuleNotFoundError: No module named '([\w.]+)'", r.stderr)
    if m:
        return "skipped", f"missing package: {m.group(1)}"
    err = [l for l in r.stderr.strip().splitlines() if l.strip()]
    return "error", (err[-1] if err else f"exit code {r.returncode}")[:300]


def step_verify(st: State) -> None:
    if P["settings"].get("verify", "none") != "docker":
        say(f"   (profile {P['name']}: examples are not run – checked by the REVIEWER instead)")
        return
    if not _docker_ok():
        say("⚠ verify: Docker is not running – examples are not checked now (run again later).")
        return
    have_bash, have_py = _image_ok(BASH_IMAGE), _image_ok(PY_IMAGE)
    if not have_bash:
        say(f"⚠ verify: image {BASH_IMAGE} missing – bash examples skipped (py destileria.py --build-image)")
    todo = []
    for it in st.items.values():
        for i, ex in enumerate(it["examples"][:3]):
            h = hashlib.sha1((ex.get("lang", "") + ex["code"]).encode()).hexdigest()[:12]
            if any(v.get("h") == h for v in it["verify"]):
                continue
            lang = (ex.get("lang") or "").lower()
            if (lang in _BASH_LANGS and have_bash) or (lang in ("python", "py", "python3") and have_py):
                todo.append((it, ex, h, lang))
    say(f"🧪 verify: {len(todo)} examples to run in containers")
    t0, done = time.time(), Counter()

    def work(job):
        it, ex, h, lang = job
        stt, out = run_bash(ex["code"]) if lang in _BASH_LANGS else run_python(ex["code"])
        if stt == "error" and lang in _BASH_LANGS:
            # TESTER: does the example only need a prepared state, or is it wrong?
            with contextlib.suppress(Exception):
                t = K.llm_json(tester_system(), f"ITEM: {it['key']}\nEXAMPLE:\n{ex['code']}\n\nOUTPUT/ERROR:\n{out[-1200:]}",
                               max_tokens=1500)
                if t.get("case") == "needs_setup" and (t.get("setup") or t.get("values")):
                    s2, o2 = run_bash(ex["code"], str(t.get("setup") or ""), t.get("values") or {})
                    if s2 == "ok":
                        return job, ("ok", o2, {"setup": t.get("setup", ""), "values": t.get("values") or {}})
                elif t.get("case") == "example_wrong":
                    fixed = str(t.get("fixed") or "")
                    s2, o2 = run_bash(fixed) if fixed else ("error", "")
                    return job, ("error", out, {"problem": t.get("problem", ""), "fixed": fixed if s2 == "ok" else "",
                                                "fixed_output": o2 if s2 == "ok" else ""})
        return job, (stt, out, {})
    with ThreadPoolExecutor(min(4, PARALLEL)) as pool:
        for n, f in enumerate(as_completed([pool.submit(work, j) for j in todo]), 1):
            with contextlib.suppress(Exception):
                (it, ex, h, lang), (stt, out, extra) = f.result()
                with _lock:
                    it["verify"].append(dict({"h": h, "code": ex["code"], "lang": lang, "status": stt, "output": out}, **extra))
                    if extra.get("fixed"):
                        # the book's example is wrong and the corrected one runs: use the corrected one, keep a note
                        it["examples"].insert(0, {"lang": lang, "code": extra["fixed"]})
                        it["verify"].append({"h": hashlib.sha1((lang + extra["fixed"]).encode()).hexdigest()[:12],
                                             "code": extra["fixed"], "lang": lang, "status": "ok", "output": extra["fixed_output"]})
                        it["book_error"] = f"{ex['code']}  →  {extra.get('problem', '')}"
                        if "book_error" not in it["flags"]:
                            it["flags"].append("book_error")
                    done[stt] += 1
                st.save()
            status_line(f"[{n}/{len(todo)}] verify · ok {done['ok']} · error {done['error']} · skipped {done['skipped']} · "
                        f"{n / max(time.time() - t0, 1) * 60:.0f}/min")
    print(file=sys.stderr)
    st.save(True)
    say(f"   ✅ verify: ok {done['ok']} · error {done['error']} · not runnable here {done['skipped']}")


# ===================================================================
#  4 DOCS – compare with the command's own --help
# ===================================================================

DOCS_SYSTEM = f"""You get the --help text of a Linux command and options that NO book in the collection explains.
Pick the options that are useful in practice (max 10) and write one flash-card item for each, from the help text only.
Answer in {LANGUAGE}. Answer ONLY with JSON: {{"items": [{{"key": "cmd -x", "kind": "option", "topic": "…",
"question": "…", "answer": "…", "example": {{"lang": "bash", "code": "…"}}}}]}}"""


def _help_options(help_text: str) -> List[str]:
    opts = []
    for ln in help_text.splitlines():
        m = re.match(r"^\s{1,10}(-[A-Za-z0-9])?(?:,\s*)?(--[A-Za-z][\w-]*)?", ln)
        if m and (m.group(1) or m.group(2)):
            opts.append(m.group(1) or m.group(2))
    return list(dict.fromkeys(opts))


def step_docs(st: State) -> None:
    if P["settings"].get("docs", "none") != "help":
        say(f"   (profile {P['name']}: no --help documentation to compare)")
        return
    if not (_docker_ok() and _image_ok(BASH_IMAGE)):
        say("⚠ docs: needs Docker + the destileria-bash image – skipped for now")
        return
    books_per_cmd: Dict[str, set] = defaultdict(set)
    for it in st.items.values():
        if it["origin"] != "books":
            continue
        m = re.match(r"^([a-z][\w.+-]{0,30})(?:\s|$)", it["key"])
        if m and it["kind"] in ("command", "option"):
            for s in it["sources"]:
                books_per_cmd[m.group(1)].add(s["book"])
    cmds = sorted(c for c, b in books_per_cmd.items() if len(b) >= 2)
    done_f = st.dir / "docs_done.json"
    done = set(json.loads(done_f.read_text(encoding="utf-8"))) if done_f.exists() else set()
    cmds = [c for c in cmds if c not in done]
    say(f"📖 docs: {len(cmds)} commands to compare with their own --help")
    added = 0
    for n, c in enumerate(cmds, 1):
        status_line(f"[{n}/{len(cmds)}] {c} --help")
        try:
            r = subprocess.run(["docker", "run", "--rm", "--network", "none", BASH_IMAGE, "bash", "-c",
                                f"{c} --help 2>&1 | head -250"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=40)
            help_text = r.stdout
            known = {it["key"].split(" ", 1)[1].split()[0] for it in st.items.values()
                     if it["key"].startswith(c + " ") and len(it["key"].split()) > 1}
            missing = [o for o in _help_options(help_text) if o not in known and o not in ("--help", "--version")]
            if missing and len(help_text) > 200:
                data = K.llm_json(DOCS_SYSTEM, f"COMMAND: {c}\nOPTIONS NO BOOK EXPLAINS: {' '.join(missing[:60])}\n\n--help:\n{help_text[:9000]}",
                                  max_tokens=4000)
                for x in data.get("items", []) if isinstance(data, dict) else []:
                    if isinstance(x, dict) and norm_key(x.get("key")) not in st.items:
                        if add_item(st, x, f"{c} --help", datetime.now().year, "docs", origin="docs"):
                            added += 1
        except Exception as e:
            K._log(f"destileria docs {c}: {e}")
            continue
        done.add(c)
        _atomic_write(done_f, json.dumps(sorted(done)))
        st.save()
    print(file=sys.stderr)
    st.save(True)
    say(f"   ✅ docs: {added} options added from the documentation (marked “from the documentation”)")


# ===================================================================
#  5 COVERAGE – ledger + random audit
# ===================================================================

def audit_system() -> str:
    return f"""ROLE: AUDITOR.
{rules("AUDITOR")}

You check a knowledge base for completeness. You get a TEXT from a book and the KEYS of knowledge items
already in the base. List ONLY real, reusable knowledge from the TEXT that is NOT covered by those items
(same format as the base). If everything is covered, return an empty list.
Answer ONLY with JSON: {{"items": [{{"key": "…", "kind": "…", "topic": "…", "question": "…", "answer": "… ({LANGUAGE})",
"example": {{"lang": "…", "code": "…"}}}}]}}"""


def step_coverage(st: State) -> dict:
    stats = Counter(r["status"] for r in st.ledger.values())
    extracted = [r for r in st.ledger.values() if r["status"] == "extracted" and not r.get("audited")]
    by_id = {}
    k = max(20, int(len(extracted) * AUDIT_PCT / 100)) if extracted else 0
    sample = random.Random(7).sample(extracted, min(k, len(extracted), 300))
    if sample:
        need_books = {r["book"] for r in sample}
        for b in need_books:
            p = DOCS / b
            if p.exists():
                for c in chunks_of(p):
                    by_id[c["id"]] = c
    say(f"🔍 coverage: {len(st.ledger)} chunks with a status · audit of {len(sample)} random read chunks")
    keys_index = defaultdict(set)
    for key in st.items:
        for w in _words(key):
            keys_index[w].add(key)

    def work(r):
        c = by_id.get(r["id"])
        if not c:
            return r, None
        near = Counter()
        for w in _words(c["text"]):
            for key in keys_index.get(w, ()):
                near[key] += 1
        keys = list(dict.fromkeys(list(r.get("items", [])) + [x for x, _ in near.most_common(120)]))
        return r, K.llm_json(audit_system(), f"KEYS ALREADY IN THE BASE:\n{', '.join(keys[:200])}\n\nTEXT:\n{c['text']}", max_tokens=4000)
    missed_chunks, added = 0, 0
    with ThreadPoolExecutor(PARALLEL) as ex:
        for n, f in enumerate(as_completed([ex.submit(work, r) for r in sample]), 1):
            with contextlib.suppress(Exception):
                r, data = f.result()
                if data is None:
                    continue
                new = [x for x in (data.get("items", []) if isinstance(data, dict) else []) if isinstance(x, dict)]
                fresh = 0
                meta_year = K.book_meta(str(DOCS / r["book"]))["year"]
                for x in new:
                    if norm_key(x.get("key")) not in st.items and add_item(st, x, r["book"], meta_year, r["id"]):
                        fresh += 1
                added += fresh
                missed_chunks += fresh > 0
                r2 = dict(r, audited=True, audit_missing=fresh)
                st.mark(r2)
                st.save()
            status_line(f"[{n}/{len(sample)}] audit · missing found in {missed_chunks} chunks · {added} items added")
    print(file=sys.stderr)
    st.save(True)
    audited = [r for r in st.ledger.values() if r.get("audited")]
    full = sum(1 for r in audited if not r.get("audit_missing"))
    cov = {"chunks": len(st.ledger), "extracted": stats["extracted"], "duplicate": stats["duplicate"],
           "no_knowledge": stats["no_knowledge"], "error": stats["error"], "audited": len(audited),
           "audit_complete_pct": round(100 * full / len(audited), 1) if audited else None, "added_by_audit": added}
    _atomic_write(st.dir / "coverage.json", json.dumps(cov, indent=1))
    say(f"   ✅ coverage: {cov['extracted']} read · {cov['duplicate']} duplicates · {cov['no_knowledge']} without knowledge · "
        f"{cov['error']} errors · audit: {cov['audit_complete_pct']}% of checked chunks fully covered ({added} items added)")
    return cov


# ===================================================================
#  LINKS – requires / alternative_to / replaced_by / part_of / see_also
# ===================================================================

LINK_TYPES = ["requires", "alternative_to", "replaced_by", "part_of", "see_also"]
LINK_LABEL = {"requires": "Needs first", "alternative_to": "Alternative", "replaced_by": "Replaced by",
              "part_of": "Part of", "see_also": "See also"}


def linker_system() -> str:
    return f"""ROLE: LINKER.
{rules("LINKER")}

You get the ITEMS OF ONE TOPIC and OTHER ITEMS of the same knowledge base (key: question).
1. For every item of the topic give its important relations to other items (from either list, never to itself).
2. "same": pairs of items that are THE SAME knowledge under two keys (same fact or rule, only other words) –
   the first key is kept, the second is merged into it. Items that only overlap or differ in a detail are NOT the same.
Answer ONLY with JSON: {{"links": [{{"from": "<key of a topic item>", "type": "{'|'.join(LINK_TYPES)}", "to": "<key>"}}],
"same": [["<key to keep>", "<key to merge into it>"]]}}"""


def merge_items(st: State, keep: str, drop: str) -> bool:
    """Two keys for the same knowledge → one item; the dropped key becomes an alias (later books confirm it)."""
    if keep == drop or keep not in st.items or drop not in st.items:
        return False
    a, b = st.items[keep], st.items.pop(drop)
    for src in b["sources"]:
        if src not in a["sources"] and len(a["sources"]) < 400:
            a["sources"].append(src)
    for ex in b["examples"]:
        if len(a["examples"]) < 6 and all(e["code"].strip() != ex["code"].strip() for e in a["examples"]):
            a["examples"].append(ex)
    year = max([x.get("year") or 0 for x in b["sources"]] or [0])
    a["variants"] = (a["variants"] + [{"answer": b["answer"], "question": b["question"], "year": year,
                                       "book": (b["sources"] or [{}])[0].get("book", "")}] + b["variants"])[:12]
    a["verify"] += [v for v in b.get("verify", []) if v not in a["verify"]]
    a["outdated"] = a.get("outdated") or b.get("outdated")
    a["links"] = [lk for lk in a.get("links", []) + b.get("links", []) if lk["to"] not in (keep, drop)]
    for it in st.items.values():
        for lk in it.get("links", []):
            if lk["to"] == drop:
                lk["to"] = keep
    st.aliases[drop] = keep
    for k, v in list(st.aliases.items()):
        if v == drop:
            st.aliases[k] = keep
    st.topic_count[b["topic"]] -= 1
    return True


def _topic_sig(its: List[dict]) -> str:
    return hashlib.sha1("|".join(sorted(it["key"] for it in its)).encode()).hexdigest()[:12]


def step_links(st: State) -> None:
    by_topic: Dict[str, List[dict]] = defaultdict(list)
    for it in st.items.values():
        by_topic[it["topic"]].append(it)
    done_f = st.dir / "links_done.json"
    done = json.loads(done_f.read_text(encoding="utf-8")) if done_f.exists() else {}
    todo = [(t, its) for t, its in by_topic.items() if done.get(t) != _topic_sig(its)]
    say(f"🕸 links: {len(todo)} topics to connect (what to learn first, alternatives, replaced, part of)")
    if not todo:
        return
    kidx = KeyIndex(st)
    system = linker_system()

    def work(job):
        t, its = job
        its = its[:60]
        mine = {it["key"] for it in its}
        text = " ".join(it["key"] + " " + it["question"] + " " + it["answer"] for it in its)
        others = [ln for ln in kidx.related(text, n=120, chars=9000).splitlines() if ln[2:].split(":", 1)[0] not in mine]
        lst = "\n".join(f"- {it['key']}: {it['question'][:140]}" for it in its)
        return job, K.llm_json(system, f"TOPIC: {t}\n\nITEMS OF THE TOPIC:\n{lst}\n\nOTHER ITEMS:\n" + "\n".join(others[:120]),
                               max_tokens=5000)
    t0, n, added, same = time.time(), 0, 0, 0
    with ThreadPoolExecutor(PARALLEL) as ex:
        for f in as_completed([ex.submit(work, j) for j in todo]):
            n += 1
            with contextlib.suppress(Exception):
                (t, its), data = f.result()
                with _lock:
                    for pair in (data.get("same", []) if isinstance(data, dict) else []):
                        if isinstance(pair, list) and len(pair) == 2:
                            k1, k2 = st.resolve(pair[0]), st.resolve(pair[1])
                            if k1 in st.items and k2 in st.items and (st.items[k1]["topic"] == t or st.items[k2]["topic"] == t):
                                same += merge_items(st, k1, k2)
                    its = [it for it in its if it["key"] in st.items]
                    for it in its:
                        it["links"] = []
                    for ln in (data.get("links", []) if isinstance(data, dict) else []):
                        if not isinstance(ln, dict):
                            continue
                        a, b, ty = st.resolve(ln.get("from")), st.resolve(ln.get("to")), str(ln.get("type", "")).lower()
                        if a in st.items and b in st.items and a != b and ty in LINK_TYPES and st.items[a]["topic"] == t:
                            lk = st.items[a].setdefault("links", [])
                            if {"type": ty, "to": b} not in lk and len(lk) < 6:
                                lk.append({"type": ty, "to": b})
                                added += 1
                    done[t] = _topic_sig([it for it in st.items.values() if it["topic"] == t])
                    _atomic_write(done_f, json.dumps(done, ensure_ascii=False))
                st.save()
            status_line(f"[{n}/{len(todo)}] links · {added} relations · {same} duplicates merged · "
                        f"{n / max(time.time() - t0, 1) * 60:.0f} topics/min")
    print(file=sys.stderr)
    st.save(True)
    say(f"   ✅ links: {added} relations · {same} items were the same knowledge under another key → merged")
    if same:
        step_merge(st)


def _toposort(nodes: List[str], edges: Dict[str, set], tie) -> List[str]:
    """Prerequisites first. edges[b] = {a, …} means a must come before b. Cycles are broken by the tie order."""
    need = {n: {a for a in edges.get(n, set()) if a in nodes and a != n} for n in nodes}
    out, left = [], set(nodes)
    while left:
        free = [n for n in left if not (need[n] & left)]
        pick = min(free or left, key=lambda n: (len(need[n] & left), tie(n)))
        out.append(pick)
        left.discard(pick)
    return out


def learning_order(st: State, mp: Dict[str, Tuple[str, str]]) -> List[Tuple[str, str]]:
    """(section, topic) in learning order: a topic comes after the topics its items need."""
    place = {k: mp.get(it["topic"], ("Other", it["topic"])) for k, it in st.items.items() if "off_topic" not in it["flags"]}
    edges: Dict[Tuple[str, str], set] = defaultdict(set)
    for k, it in st.items.items():
        if k not in place:
            continue
        for lk in it.get("links", []):
            if lk["type"] == "requires" and lk["to"] in place and place[lk["to"]] != place[k]:
                edges[place[k]].add(place[lk["to"]])
            if lk["type"] == "part_of" and lk["to"] in place and place[lk["to"]] != place[k]:
                edges[place[k]].add(place[lk["to"]])
    nodes = sorted(set(place.values()))
    size = Counter(place.values())
    lv = section_levels(st, mp)
    return _toposort(nodes, edges, lambda n: (lv.get(n[0], 3), -size[n], n))


LEVEL_SYSTEM = """You order the sections of a knowledge base for a learner, from the basics to the advanced.
Give every section a level: 1 = first things a beginner must know, 2 = core, 3 = intermediate, 4 = advanced,
5 = specialised / optional. Answer ONLY with JSON: {"levels": {"<section>": 1}}"""


def section_levels(st: State, mp) -> Dict[str, int]:
    f = st.dir / "sections.json"
    lv: Dict[str, int] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    secs = sorted({mp.get(it["topic"], ("Other", it["topic"]))[0] for it in st.items.values()})
    missing = [x for x in secs if x not in lv]
    if missing:
        with contextlib.suppress(Exception):
            data = K.llm_json(LEVEL_SYSTEM, f"DOMAIN: {st.domain}\nSECTIONS:\n" + "\n".join(secs), max_tokens=2000)
            for k, v in (data.get("levels", {}) if isinstance(data, dict) else {}).items():
                with contextlib.suppress(Exception):
                    lv[str(k)] = max(1, min(5, int(v)))
        for x in missing:
            lv.setdefault(x, 3)
        _atomic_write(f, json.dumps(lv, ensure_ascii=False, indent=1))
    return lv


def write_map(st: State, order: List[Tuple[str, str]], files: Dict[Tuple[str, str], str], mp) -> None:
    """map.md – the domain as a diagram (Mermaid): sections, topics, and which topic needs which."""
    place = {k: mp.get(it["topic"], ("Other", it["topic"])) for k, it in st.items.items() if "off_topic" not in it["flags"]}
    w: Counter = Counter()
    for k, it in st.items.items():
        for lk in it.get("links", []):
            if k in place and lk["type"] == "requires" and lk["to"] in place and place[lk["to"]] != place[k]:
                w[(place[lk["to"]], place[k])] += 1
    top = order[:80]
    ids = {t: f"t{i}" for i, t in enumerate(top)}
    L = [f"# {st.domain} – map", "", "Arrows: *topic A → topic B* = B needs things from A first. (n) = place in the learning path.", "",
         "```mermaid", "flowchart LR"]
    by_sec: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    for t in top:
        by_sec[t[0]].append(t)
    for si, (sec, ts) in enumerate(sorted(by_sec.items())):
        L.append(f'  subgraph s{si}["{sec.replace(chr(34), "")}"]')
        for t in ts:
            L.append(f'    {ids[t]}["{t[1].replace(chr(34), "")} ({order.index(t) + 1})"]')
        L.append("  end")
    for (a, b), n in w.most_common(160):
        if a in ids and b in ids:
            L.append(f"  {ids[a]} --> {ids[b]}")
    L += ["```", ""]
    _atomic_write(st.dir / "map.md", "\n".join(L))


def _parents(items: Dict[str, dict]) -> Dict[str, str]:
    """For the mind map: an item hangs under the item it is part of ("ls -l" under "ls", a strategy rule under its
    strategy). From part_of links, else from the key ("ls -l" starts with "ls ")."""
    par: Dict[str, str] = {}
    keys = set(items)
    for k, it in items.items():
        p = next((lk["to"] for lk in it.get("links", []) if lk["type"] == "part_of" and lk["to"] in keys), "")
        if not p:
            parts = k.split(" ")
            for n in range(len(parts) - 1, 0, -1):
                cand = " ".join(parts[:n])
                if cand in keys and cand != k:
                    p = cand
                    break
        if p:
            par[k] = p
    for k in list(par):                                    # no loops
        seen, x = {k}, par.get(k)
        while x:
            if x in seen:
                par.pop(k, None)
                break
            seen.add(x)
            x = par.get(x)
    return par


def write_mindmap(st: State, order: List[Tuple[str, str]], mp) -> Optional[Path]:
    """mindmap.html – the distilled knowledge as a radial mind map: domain → sections → topics → items → options →
    answer / example / additions. Opens in the browser (panel: step 5 → Mind map)."""
    tpl = MCP / "templates" / "mindmap.html"
    if not tpl.exists():
        return None
    its = {k: it for k, it in st.items.items() if "off_topic" not in it["flags"]}
    par = _parents(its)
    secs: List[dict] = []
    for sec, top in order:
        if not secs or secs[-1]["name"] != sec:
            found = next((x for x in secs if x["name"] == sec), None)
            if not found:
                secs.append({"name": sec, "topics": []})
                found = secs[-1]
            found["topics"].append(top)
        else:
            secs[-1]["topics"].append(top)
    data = {"domain": st.domain, "kinds": P["kinds"], "sections": secs, "topics": [t for _, t in order], "items": [
        {"k": k, "kind": it["kind"], "t": mp.get(it["topic"], ("Other", it["topic"]))[1], "q": it["question"][:300],
         "a": it["answer"][:600], "e": (it["examples"][0]["code"][:900] if it["examples"] else ""),
         "v": [v["answer"][:300] for v in it["variants"][-3:] if v.get("answer") and v["answer"] != it["answer"]],
         "o": it.get("outdated_note", "")[:300], "b": len({x["book"] for x in it["sources"]}),
         "l": [{"t": lk["type"], "to": lk["to"]} for lk in it.get("links", []) if lk["to"] in its and lk["type"] != "part_of"][:6],
         "parent": par.get(k, "")} for k, it in its.items()]}
    html_ = tpl.read_text(encoding="utf-8").replace("__TITLE__", f"{st.domain} – Destileria").replace(
        "__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    out = st.dir / "mindmap.html"
    _atomic_write(out, html_)
    return out


# ===================================================================
#  7 WRITE – sections, topics, pages
# ===================================================================

ORG_SYSTEM = """You organise topic names of a knowledge base into a clean structure.
Map every given topic name to a canonical topic (merge synonyms, e.g. "File listing" and "Listing files") and put each
canonical topic into a section (8–25 sections for the whole domain, e.g. "Files and directories", "Permissions").
Reuse the EXISTING canonical topics and sections when they fit.
Answer ONLY with JSON: {"map": {"<given topic>": ["<section>", "<canonical topic>"]}}"""

_KIND_ORDER = {"command": 0, "option": 1, "syntax": 2, "function": 3, "config": 4, "procedure": 5, "concept": 6, "tip": 7, "warning": 8}


def organise(st: State) -> Dict[str, Tuple[str, str]]:
    f = st.dir / "topics.json"
    mp: Dict[str, List[str]] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    cnt = Counter(it["topic"] for it in st.items.values())
    todo = [t for t, _ in cnt.most_common() if t not in mp]
    for i in range(0, len(todo), 250):
        part = todo[i:i + 250]
        existing = sorted({tuple(v) for v in mp.values()})[:400]
        try:
            data = K.llm_json(ORG_SYSTEM, "EXISTING (section → topic):\n" + "\n".join(f"{a} → {b}" for a, b in existing)
                              + "\n\nTOPICS TO MAP:\n" + "\n".join(part), max_tokens=8000)
            for k, v in (data.get("map", {}) if isinstance(data, dict) else {}).items():
                if isinstance(v, list) and len(v) == 2:
                    mp[k] = [str(v[0])[:60], str(v[1])[:80]]
        except Exception as e:
            K._log(f"destileria organise: {e}")
        for t in part:
            mp.setdefault(t, ["Other", t])
        _atomic_write(f, json.dumps(mp, ensure_ascii=False, indent=1))
    return {k: tuple(v) for k, v in mp.items()}


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "topic"


def _best_run(it: dict) -> Optional[dict]:
    ok = [v for v in it["verify"] if v["status"] == "ok"]
    return ok[0] if ok else None


def _item_order(its: List[dict]) -> List[dict]:
    """Inside a topic: what an item needs comes before it; otherwise by kind, then name."""
    keys = [it["key"] for it in its]
    by = {it["key"]: it for it in its}
    edges = {it["key"]: {lk["to"] for lk in it.get("links", []) if lk["type"] in ("requires", "part_of")} for it in its}
    order = _toposort(keys, edges, lambda k: (_KIND_ORDER.get(by[k]["kind"], 99), k))
    return [by[k] for k in order]


def step_write(st: State) -> Dict[str, Tuple[str, str]]:
    for bk in books(st.domain):                    # page numbers also for items distilled before pages were kept
        with contextlib.suppress(Exception):
            chunks_of(bk)
    mp = organise(st)
    pages = st.dir / "pages"
    if pages.exists():
        for old in pages.glob("*.md"):
            old.unlink()
    pages.mkdir(parents=True, exist_ok=True)
    tree: Dict[str, Dict[str, List[dict]]] = defaultdict(lambda: defaultdict(list))
    for it in st.items.values():
        if "off_topic" in it["flags"]:
            continue                       # not about this domain – listed in review.md only
        sec, top = mp.get(it["topic"], ("Other", it["topic"]))
        tree[sec][top].append(it)
    order = learning_order(st, mp)
    files = {t: f"{n:03d}_{_slug(t[1])}.md" for n, t in enumerate(order, 1)}
    page_of = {it["key"]: files[mp.get(it["topic"], ("Other", it["topic"]))] for it in st.items.values()
               if "off_topic" not in it["flags"]}
    for (sec, top), fn in files.items():
        its = _item_order(tree[sec][top])
        L = [f"# {top}", "", f"_{sec} · {len(its)} items · step {order.index((sec, top)) + 1} of {len(order)} in the learning path_", ""]
        for it in its:
            books_n = len({s["book"] for s in it["sources"]})
            badge = []
            if it["origin"] == "docs":
                badge.append("from the documentation")
            else:
                badge.append(f"{books_n} book{'s' if books_n != 1 else ''}")
            if it.get("outdated"):
                badge.append("⚠ outdated")
            run = _best_run(it)
            if run:
                badge.append("✅ example ran")
            if "doubt" in it["flags"]:
                badge.append(f"⚠ check: {it.get('review', {}).get('problem', '')[:120]}")
            L += [f"### `{it['key']}`", "", f"**{it['question']}**", "", it["answer"], ""]
            if it.get("outdated_note"):
                L += [f"> ⚠ {it['outdated_note']}", ""]
            for ex in it["examples"][:2]:
                L += [f"```{ex.get('lang') or ''}", ex["code"].rstrip(), "```", ""]
            if run and run.get("setup"):
                L += [f"<sub>tested after: `{run['setup'].strip()[:150]}`</sub>", ""]
            if run and run["output"].strip():
                L += ["Output:", "", "```text", "\n".join(run["output"].splitlines()[:15]), "```", ""]
            if it.get("book_error"):
                L += [f"> ✏ corrected – a book had: {it['book_error'][:200]}", ""]
            rel = defaultdict(list)
            for lk in it.get("links", []):
                if lk["to"] in page_of:
                    tgt = page_of[lk["to"]]
                    rel[lk["type"]].append(f"[`{lk['to']}`]({tgt})" if tgt != fn else f"`{lk['to']}`")
            if rel:
                L += [" · ".join(f"**{LINK_LABEL[t]}:** " + ", ".join(rel[t]) for t in LINK_TYPES if rel.get(t)), ""]
            src = sources_line(it)
            if src:
                badge.append("📖 " + src)
            L += [f"<sub>{' · '.join(badge)}</sub>", ""]
        _atomic_write(pages / fn, "\n".join(L))
    index = [f"# {st.domain} – Destileria", "",
             f"_{len(st.items)} knowledge items from {len(books(st.domain))} books · profile **{P['name']}** · "
             f"{datetime.now():%Y-%m-%d}_ · [map](map.md)", "", "## Learning path", "",
             "Topics in the order to learn them – what a topic needs comes before it.", ""]
    for n, t in enumerate(order, 1):
        index.append(f"{n}. [{t[1]}](pages/{files[t]}) – {len(tree[t[0]][t[1]])} · _{t[0]}_")
    index += ["", "## By section", ""]
    for sec in sorted(tree):
        index += [f"### {sec}", ""]
        for top in sorted(tree[sec], key=lambda x: order.index((sec, x))):
            index.append(f"- [{top}](pages/{files[(sec, top)]}) – {len(tree[sec][top])}")
        index.append("")
    _atomic_write(st.dir / "000_Index.md", "\n".join(index))
    write_map(st, order, files, mp)
    write_mindmap(st, order, mp)
    review(st)
    say(f"   ✅ write: {len(order)} topic pages in {len(tree)} sections, in learning order → {st.dir / '000_Index.md'} · map.md")
    return mp


def review(st: State) -> None:
    conf = [it for it in st.items.values() if "conflict" in it["flags"]]
    err = [it for it in st.items.values() if it["verify"] and not any(v["status"] == "ok" for v in it["verify"])
           and any(v["status"] == "error" for v in it["verify"])]
    single = [it for it in st.items.values() if it["origin"] == "books" and len({s["book"] for s in it["sources"]}) == 1]
    doubt = [it for it in st.items.values() if "doubt" in it["flags"]]
    L = [f"# {st.domain} – needs your decision", "",
         f"- The model doubts the item: **{len(doubt)}**",
         f"- Books disagree: **{len(conf)}**", f"- Example does not run: **{len(err)}**",
         f"- From one book only (kept, just less confirmed): {len(single)}", "", "## The model doubts", ""]
    for it in doubt[:800]:
        r = it.get("review", {})
        L += [f"- `{it['key']}` – **{r.get('verdict')}**: {r.get('problem', '')}  ",
              f"  answer now: {it['answer'][:200]}  ", f"  suggested: {r.get('correction', '')[:300]}"]
    off = [it for it in st.items.values() if "off_topic" in it["flags"]]
    L += ["", f"## Not about this domain – left out of pages and cards ({len(off)})", ""]
    L += [f"- `{it['key']}` – {it['answer'][:150]}" for it in off[:500]]
    L += ["", "## Books disagree", ""]
    L += [f"- `{it['key']}` – {it.get('conflict', '')}" for it in conf[:500]]
    fixed = [it for it in st.items.values() if it.get("book_error")]
    L += ["", "## Wrong in a book – corrected automatically (the corrected example runs)", ""]
    L += [f"- `{it['key']}` – {it['book_error'][:220]}" for it in fixed[:500]]
    L += ["", "## Example does not run", ""]
    for it in err[:500]:
        v = it["verify"][-1]
        L += [f"- `{it['key']}` – {v['output'][:200]!r}"]
    _atomic_write(st.dir / "review.md", "\n".join(L))


# ===================================================================
#  7 CARDS
# ===================================================================

def cardmaker_system() -> str:
    return f"""ROLE: CARDMAKER.
{rules("CARDMAKER")}

You get knowledge items (key, kind, topic, question, answer). For each item make 0–4 cards following the rules above.
Language: {LANGUAGE}. Names, commands, code and formulas stay exactly as they are.
Answer ONLY with JSON: {{"cards": [{{"key": "<item key>", "type": "basic", "front": "…", "back": "…"}},
{{"key": "<item key>", "type": "cloze", "text": "… {{{{c1::…}}}} …"}}]}}"""


def _card_check_text() -> str:
    try:
        return _sections(CARD_RULES_FILE.read_text(encoding="utf-8")).get("ROLE: CARDCHECK", "")
    except Exception:
        return ""


def cardfix_system() -> str:
    return f"""ROLE: CARDCHECK.
{rules("CARDMAKER")}

{_card_check_text()}
You get cards that broke the rules, each with the problems found and the item it comes from. Rewrite them so they
follow the rules – split a card in two if it holds two facts, drop a card that cannot be fixed.
Language: {LANGUAGE}. Answer ONLY with JSON in the same format: {{"cards": [{{"key": "<item key>", "type": "basic|cloze", …}}]}}"""


_YESNO = re.compile(r"^(is|are|was|were|does|do|did|can|could|should|will|would|has|have|must|da li|je li)\b", re.I)
_VAGUE = re.compile(r"\b(it|this|these|they|them|the above|the former|the latter)\b", re.I)
_SOURCE = re.compile(r"\b(the author|this book|the book|the text|this chapter|the chapter|in the example above)\b", re.I)
_COMPOUND = re.compile(r"\b(and|as well as)\s+(how|why|what|when|which|where)\b|^(list|name all|name the|enumerate)\b", re.I)
_EXPLAIN = re.compile(r"^(explain|describe|discuss|what do you know|tell me|summari[sz]e)\b", re.I)
_FUNCTION = {"the", "a", "an", "is", "are", "and", "or", "of", "to", "in", "on", "it", "be", "as", "by", "for", "with"}
_CONTENT = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{3,}")
_CLOZE = re.compile(r"\{\{c(\d+)::(.*?)(?:::[^}]*)?\}\}")


def card_problems(c: dict) -> List[str]:
    """Deterministic screens for one card (rules 1, 3, 5, 7, 8, 12 of CARDMAKER). Empty list = the card passes."""
    pr: List[str] = []
    if c["type"] == "basic":
        f, b = c["front"].strip(), c["back"].strip()
        if len(b.split()) > 20:
            pr.append("answer_too_long")
        if _YESNO.match(f):
            pr.append("yes_no")
        if _VAGUE.search(f) and len(f.split()) < 9:
            pr.append("ambiguous_reference")
        if _SOURCE.search(f):
            pr.append("needs_the_source")
        if _COMPOUND.search(f) or f.count("?") > 1:
            pr.append("compound")
        if _EXPLAIN.match(f):
            pr.append("explain_question")
        bw = {w.lower() for w in _CONTENT.findall(b)}
        fw = {w.lower() for w in _CONTENT.findall(f)}
        if len(bw) >= 2 and len(bw & fw) / len(bw) > 0.5:
            pr.append("answer_in_question")
    elif c["type"] == "cloze":
        t = c["text"]
        cl = _CLOZE.findall(t)
        if not cl:
            return ["no_cloze"]
        if len({n for n, _ in cl}) > 3:
            pr.append("too_many_clozes")
        for _, hidden in cl:
            h = hidden.strip()
            if h.lower() in _FUNCTION or len(h) < 2:
                pr.append("trivial_cloze")
            elif len(h.split()) > 8:
                pr.append("cloze_too_long")
        if len(_CLOZE.sub(" ", t).split()) < 4:
            pr.append("cloze_no_context")
        if _SOURCE.search(t):
            pr.append("needs_the_source")
    return pr


def _norm_front(c: dict) -> str:
    t = c["front"] if c["type"] == "basic" else _CLOZE.sub("…", c["text"])
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def _card_hash(it: dict) -> str:
    ex = it["examples"][0]["code"] if it["examples"] else ""
    return hashlib.sha1(f"{it['question']}|{it['answer']}|{it.get('outdated_note', '')}|{ex}|v2".encode()).hexdigest()[:12]


def _fallback_cards(it: dict) -> List[dict]:
    return [{"type": "basic", "front": it["question"], "back": it["answer"]}]


def _parse_cards(st: State, data) -> Dict[str, List[dict]]:
    got: Dict[str, List[dict]] = defaultdict(list)
    for c in (data.get("cards", []) if isinstance(data, dict) else []):
        if not isinstance(c, dict):
            continue
        k = st.resolve(c.get("key", ""))
        if c.get("type") == "cloze" and "{{c" in str(c.get("text", "")):
            got[k].append({"type": "cloze", "text": str(c["text"]).strip()})
        elif c.get("type") == "basic" and str(c.get("front", "")).strip() and str(c.get("back", "")).strip():
            got[k].append({"type": "basic", "front": str(c["front"]).strip(), "back": str(c["back"]).strip()})
    return got


def make_small_cards(st: State, items: List[dict]) -> Dict[str, List[dict]]:
    """Every item → 0–4 small cards (CARDMAKER). Every card is screened by rules; items with failing cards go back to
    the model once (CARDCHECK) with the problems named. Cached per item; only new or changed items are asked."""
    cf = st.dir / "cards_cache.json"
    cache = json.loads(cf.read_text(encoding="utf-8")) if cf.exists() else {}
    todo = [it for it in items if cache.get(it["key"], {}).get("h") != _card_hash(it)]
    say(f"🃏 small cards: {len(items) - len(todo)} items already have cards · {len(todo)} to make now")
    by_key = {it["key"]: it for it in items}
    stats: Counter = Counter()
    fixed_examples: List[str] = []

    def item_text(it):
        return (f"ITEM key={it['key']} · kind={it['kind']} · topic={it['topic']}\nQ: {it['question']}\nA: {it['answer']}"
                + (f"\nOUTDATED: {it['outdated_note']}" if it.get("outdated_note") else ""))

    def work(b):
        data = K.llm_json(cardmaker_system(), "\n\n".join(item_text(it) for it in b), max_tokens=6000)
        got = _parse_cards(st, data)
        bad = {k: cs for k, cs in got.items() if any(card_problems(c) for c in cs)}
        n_bad = sum(1 for cs in got.values() for c in cs if card_problems(c))
        if bad:                                      # one repair round for the items whose cards broke a rule
            lines = []
            for k, cs in bad.items():
                lines.append(item_text(by_key[k]) if k in by_key else f"ITEM key={k}")
                for c in cs:
                    txt = f"front: {c['front']} | back: {c['back']}" if c["type"] == "basic" else f"cloze: {c['text']}"
                    lines.append(f"  CARD ({c['type']}) {txt}  → problems: {', '.join(card_problems(c)) or 'none'}")
            with contextlib.suppress(Exception):
                fixed = _parse_cards(st, K.llm_json(cardfix_system(), "\n".join(lines), max_tokens=6000))
                for k in bad:
                    new = fixed.get(k)
                    if new and sum(bool(card_problems(c)) for c in new) < sum(bool(card_problems(c)) for c in bad[k]):
                        if len(fixed_examples) < 25:
                            old = bad[k][0]
                            fixed_examples.append(f"- `{k}`: {old.get('front') or old.get('text')} → "
                                                  f"{new[0].get('front') or new[0].get('text')}")
                        got[k] = new
        return b, got, n_bad
    batches = [todo[i:i + 8] for i in range(0, len(todo), 8)]
    t0, n, made = time.time(), 0, 0
    with ThreadPoolExecutor(PARALLEL) as ex:
        for f in as_completed([ex.submit(work, b) for b in batches]):
            n += 1
            try:
                b, got, n_bad = f.result()
            except Exception:
                continue                                   # those items get one simple card now, retried next time
            stats["first_pass_failed"] += n_bad
            with _lock:
                for it in b:
                    cs = [c for c in got.get(it["key"], []) if not card_problems(c)] or got.get(it["key"], [])[:1]
                    cs = cs[:4]
                    cache[it["key"]] = {"h": _card_hash(it), "cards": cs}   # [] = trivia, no card (rule 14)
                    made += len(cs)
                _atomic_write(cf, json.dumps(cache, ensure_ascii=False))
            status_line(f"[{n}/{len(batches)}] small cards · {made} cards · {n / max(time.time() - t0, 1) * 60:.0f} batches/min")
    if batches:
        print(file=sys.stderr)
    out = {it["key"]: (cache[it["key"]]["cards"] if it["key"] in cache else _fallback_cards(it)) for it in items}
    cards_report(st, out, stats, fixed_examples)
    return out


def cards_report(st: State, out: Dict[str, List[dict]], stats: Counter, fixed_examples: List[str]) -> None:
    probs: Counter = Counter()
    examples: Dict[str, List[str]] = defaultdict(list)
    fronts: Dict[str, List[str]] = defaultdict(list)
    all_cards = [(k, c) for k, cs in out.items() for c in cs]
    for k, c in all_cards:
        for pr in card_problems(c):
            probs[pr] += 1
            if len(examples[pr]) < 5:
                examples[pr].append(f"`{k}`: " + (c.get("front") or c.get("text", ""))[:120])
        fronts[_norm_front(c)].append(k)
    dup = {f: ks for f, ks in fronts.items() if len(set(ks)) > 1}
    n_items = len(out)
    L = [f"# {st.domain} – flash card quality", "",
         f"{len(all_cards)} cards from {n_items} items (≈{len(all_cards) / max(n_items, 1):.1f} per item) · "
         f"{sum(1 for c in out.values() if not c)} items had no card worth making (trivia) · "
         f"{sum(1 for _, c in all_cards if c['type'] == 'cloze')} cloze · {sum(1 for _, c in all_cards if c['type'] == 'basic')} basic", "",
         f"This run: {stats['first_pass_failed']} cards broke a rule on the first try and went back to the model once.", "",
         "Rules: app\\destileria_rules.md → ROLE: CARDMAKER / CARDCHECK (Wozniak's 20 rules, Matuschak's prompt principles).", "",
         "## Cards that still break a rule", ""]
    if not probs:
        L.append("None. ✅")
    for pr, n in probs.most_common():
        L += [f"- **{pr}** ×{n}"] + [f"  - {e}" for e in examples[pr]]
    L += ["", f"## Questions that look alike in different items ({len(dup)}) – may be confused in Anki", ""]
    L += [f"- {f[:100]} – {', '.join(sorted(set(ks)))[:200]}" for f, ks in list(dup.items())[:40]]
    if fixed_examples:
        L += ["", "## Examples of cards repaired this run", ""] + fixed_examples
    _atomic_write(st.dir / "cards_report.md", "\n".join(L) + "\n")
    say(f"   card check: {sum(probs.values())} cards still break a rule · {len(dup)} look-alike questions → cards_report.md")


def step_cards(st: State, mp: Optional[Dict[str, Tuple[str, str]]] = None) -> str:
    import learn
    mp = mp or {k: tuple(v) for k, v in (json.loads((st.dir / "topics.json").read_text(encoding="utf-8"))
                                          if (st.dir / "topics.json").exists() else {}).items()}
    if not mp:
        mp = organise(st)
    cd = st.dir / "_cards"
    if cd.exists():
        shutil.rmtree(cd)
    cd.mkdir(parents=True)
    per: Dict[str, dict] = {}
    order = learning_order(st, mp)
    rank = {t: n for n, t in enumerate(order, 1)}
    by_topic: Dict[Tuple[str, str], List[dict]] = defaultdict(list)
    for it in st.items.values():
        if "off_topic" not in it["flags"]:
            by_topic[mp.get(it["topic"], ("Other", it["topic"]))].append(it)
    ordered = [x for t in order for x in _item_order(by_topic[t])]
    small = make_small_cards(st, ordered)
    n_items = 0
    for it in ordered:
        sec, top = mp.get(it["topic"], ("Other", it["topic"]))
        # id stays the topic slug (Anki keeps the review history by it); the file name carries the learning order
        d = per.setdefault(top, {"id": _slug(top), "file": f"{rank.get((sec, top), 999):03d}_{_slug(top)}",
                                 "topic": top, "section": sec, "cards": []})
        n_items += 1
        for i, c in enumerate(small.get(it["key"], [])):
            c = dict(c, guid=f"{it['key']}#{i}")
            if i == 0 and c["type"] == "basic":            # the first card also shows the example as context
                ex = it["examples"][0] if it["examples"] else None
                if ex:
                    c["back"] += f"\n\n```{ex.get('lang') or ''}\n{ex['code'].rstrip()}\n```"
                if it.get("outdated_note"):
                    c["back"] += f"\n\n⚠ {it['outdated_note']}"
            d["cards"].append(c)
        run = _best_run(it)
        if run and run["output"].strip() and len(run["code"].splitlines()) <= 12 and len(run["output"]) < 500:
            d["cards"].append({"type": "code", "front": run["code"], "back": run["output"],
                               "lang": "bash" if run["lang"] in _BASH_LANGS else "python"})
    for d in per.values():
        _atomic_write(cd / f"{d['file']}.json", json.dumps(d, ensure_ascii=False, indent=1))
    n_cards = sum(len(d["cards"]) for d in per.values())
    say(f"   {n_items} items → {n_cards} small cards (≈{n_cards / max(n_items, 1):.1f} per item), in the learning order")
    return learn.build_anki(st.domain, cards_dir=cd, out_dir=st.dir, deck_root="Destileria", secs={},
                            apkg_name=f"{st.domain}_destileria.apkg")


# ===================================================================
#  status, image, CLI
# ===================================================================

# ===================================================================
#  NEW KNOWLEDGE AREA – your own domains (medicine, history, …)
# ===================================================================

PROFILE_WRITER = """You write a profile for Destileria, a tool that distils many books of ONE knowledge area into one exact,
checked knowledge base and then into flash cards. A profile says what counts as knowledge in that area.
Write the profile for the area given by the user, in EXACTLY the format of the example (same headings, same SETTINGS
keys, English, concise). Choose:
- match: words of folder names that mean this area (English and Serbian, singular/plural), comma separated
- kinds: 8–12 item kinds that fit the area, most basic first (e.g. medicine: term, anatomy, physiology, disease, symptom,
  diagnosis, drug, dosage_rule, procedure, guideline, warning)
- example, keys, questions: what a good example is, how keys are written, what to ask the text
- ## RULES, ## ROLE: EXTRACTOR, ## ROLE: REVIEWER: what is special for this area – evidence, sources, dates, safety
  (for medicine and health: no diagnosis or treatment advice for a person, keep doses and contraindications complete,
  mark evidence level and guideline year; for history: dates, places, sources and historiography views; for military:
  doctrine, terms, organisation, history – no instructions for weapons or attacks)
- ## CARDS: what good flash cards in this area look like
Answer with the profile file only, no explanation."""


def _slug_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip()).strip("_")


def new_domain(name: str, profile: str = "", make_profile: bool = False) -> str:
    folder = _slug_name(name)
    if not folder or folder.startswith("_"):
        raise SystemExit("❌ Give a name with letters or digits, e.g. Medicine, History, Military")
    root_dir = MCP.parent if MCP.name.lower() == "app" else MCP
    inp = Path(os.environ.get("INPUT_DIR") or root_dir / "Input_Books") / folder
    docs = DOCS / folder
    inp.mkdir(parents=True, exist_ok=True)
    docs.mkdir(parents=True, exist_ok=True)
    L = [f"📁 knowledge area '{folder}'", f"   books go to:   {inp}", f"   Markdown in:   {docs}"]
    if make_profile:
        pname = folder.lower()
        pf = PROFILES_DIR / f"{pname}.md"
        if pf.exists():
            L.append(f"   profile '{pname}' already exists – kept: {pf}")
        else:
            example = (PROFILES_DIR / "trading.md").read_text(encoding="utf-8") if (PROFILES_DIR / "trading.md").exists() else ""
            text = ""
            with contextlib.suppress(Exception):
                data = K.llm_json(PROFILE_WRITER + '\nAnswer ONLY with JSON: {"profile": "<the whole file>"}',
                                  f"AREA: {name}\n\nEXAMPLE PROFILE (format only):\n\n{example}", max_tokens=4000)
                text = data.get("profile", "") if isinstance(data, dict) else ""
            text = re.sub(r"^```\w*\n|\n```\s*$", "", (text or "").strip())
            if "## SETTINGS" not in text or "kinds:" not in text:
                base = (PROFILES_DIR / "general.md").read_text(encoding="utf-8")
                text = re.sub(r"^# .*$", f"# Profile: {pname} – {name}", base, count=1, flags=re.M)
                text = re.sub(r"^match:.*$", f"match: {folder.lower()}, {name.strip().lower()}", text, count=1, flags=re.M)
                L.append("   (the LLM did not answer – the profile starts as a copy of 'general'; edit it)")
            text = re.sub(r"^# .*$", f"# Profile: {pname} – {name}", text, count=1, flags=re.M) if text.startswith("#") else \
                f"# Profile: {pname} – {name}\n\n" + text
            PROFILES_DIR.mkdir(parents=True, exist_ok=True)
            _atomic_write(pf, text.rstrip() + "\n")
            L.append(f"   ✨ new profile '{pname}': {pf}  – read it and edit what is wrong (it is plain text)")
        profile = pname
    if profile:
        profile_for(folder, profile)
        L.append(f"   profile: {profile} (remembered for this area)")
    else:
        L.append(f"   profile: {match_profile(folder)} (chosen by the folder name; change it any time)")
    L += ["", "Next: put the books (PDF, EPUB …) into the books folder, then in the panel: step 1 → Convert new books,",
          "step 5 → Distil the next book(s) for this area."]
    return "\n".join(L)


def profiles_report() -> str:
    L = ["Profiles (app\\profiles\\*.md):"]
    for n in list_profiles():
        L.append(f"  {n:<11} {load_profile(n)['title']}")
    doms = sorted(p.name for p in DOCS.iterdir() if p.is_dir() and not p.name.startswith("_")) if DOCS.exists() else []
    if doms:
        L += ["", "Domains → profile (change: --run <domain> --profile <name>):"]
        for d in doms:
            saved = (root(d) / "profile.json").exists()
            L.append(f"  {d:<20} {profile_for(d)}{'' if saved else '  (by folder name)'}")
    return "\n".join(L)


def status(domain: str) -> str:
    st = State(domain) if root(domain).exists() else None
    prof = profile_for(domain)
    if not st or not st.ledger:
        return f"🍶 {domain}: Destileria has not started yet (profile: {prof}) – py destileria.py --run {domain}"
    c = Counter(r["status"] for r in st.ledger.values())
    total = sum(len(chunks_of(p)) for p in books(domain))
    its = st.items.values()
    ver = Counter(v["status"] for it in its for v in it["verify"])
    cov = json.loads((st.dir / "coverage.json").read_text(encoding="utf-8")) if (st.dir / "coverage.json").exists() else {}
    nl = sum(len(i.get("links", [])) for i in its)
    pend = _batches(st).get("pending")
    if pend:
        return (f"⏸ {domain}: batch {pend['n']} ({pend['label']}) waits for your decision → {st.dir / 'batch_latest.md'}\n"
                + status_line_plain(st, prof, c, total, its, ver, cov, nl))
    return status_line_plain(st, prof, c, total, its, ver, cov, nl)


def status_line_plain(st, prof, c, total, its, ver, cov, nl) -> str:
    domain = st.domain
    return (f"🍶 {domain} · profile {prof}: {len(st.ledger)}/{total} chunks have a status ({100 * len(st.ledger) / max(total, 1):.0f}%) · "
            f"new knowledge {c['extracted']} · only confirmed {c['confirmed']} · repeated text {c['duplicate']} · "
            f"no knowledge {c['no_knowledge']} · errors {c['error']}\n"
            f"   items: {len(st.items)} · links {nl} · from documentation {sum(1 for i in its if i['origin'] == 'docs')} · "
            f"examples ran ok {ver['ok']} / error {ver['error']} / not runnable {ver['skipped']}\n"
            f"   audit: {cov.get('audit_complete_pct', '–')}% of checked chunks fully covered · "
            f"Anki: {'✅' if (st.dir / f'{domain}_destileria.apkg').exists() else 'not built yet'} · folder {st.dir}")


def build_image() -> str:
    df = MCP / "docker_code" / "Dockerfile.bash"
    if not df.exists():
        return f"❌ {df} is missing"
    r = subprocess.run(["docker", "build", "-t", BASH_IMAGE, "-f", str(df), str(df.parent)])
    return "✅ image destileria-bash built" if r.returncode == 0 else "❌ docker build failed (see above)"


STEPS = ["extract", "merge", "review", "verify", "docs", "coverage", "links", "write", "cards"]


# ===================================================================
#  BATCHES – read some books, write a review, wait for your decision
# ===================================================================

_SNAP_FILES = ["items.json", "aliases.json", "topics.json", "sections.json", "links_done.json", "coverage.json"]


def _batches(st: State) -> dict:
    f = st.dir / "batches.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"pending": None, "history": []}


def _save_batches(st: State, b: dict) -> None:
    _atomic_write(st.dir / "batches.json", json.dumps(b, ensure_ascii=False, indent=1))


def batch_books(st: State) -> List[str]:
    """Books (relative names as in the ledger) read in this run: the next BOOKS_LIMIT books that still have unread parts."""
    if not BOOKS_LIMIT:
        return []
    out = []
    for p in books(st.domain):
        cs = chunks_of(p)
        if any(st.ledger.get(c["id"], {}).get("status", "error") == "error" for c in cs):
            out.append(cs[0]["book"] if cs else str(p))
        if len(out) >= BOOKS_LIMIT:
            break
    return out


def start_batch(st: State, label: str) -> dict:
    snap = st.dir / "_batch_snapshot"
    if snap.exists():
        shutil.rmtree(snap)
    snap.mkdir(parents=True)
    st.save(True)
    for f in _SNAP_FILES:
        if (st.dir / f).exists():
            shutil.copy2(st.dir / f, snap / f)
    lines = len(st.ledger_f.read_text(encoding="utf-8").splitlines()) if st.ledger_f.exists() else 0
    b = _batches(st)
    n = len(b["history"]) + 1
    b["pending"] = {"n": n, "label": label, "books": batch_books(st), "started": datetime.now().isoformat(timespec="seconds"),
                    "ledger_lines": lines, "existed": [f for f in _SNAP_FILES if (st.dir / f).exists()], "profile": P["name"]}
    _save_batches(st, b)
    return b["pending"]


def batch_report(st: State, pend: dict) -> Path:
    """What this batch changed in the knowledge base, so you can judge it before going on."""
    snap = st.dir / "_batch_snapshot"
    before = json.loads((snap / "items.json").read_text(encoding="utf-8")) if (snap / "items.json").exists() else {}
    now = st.items
    lines = st.ledger_f.read_text(encoding="utf-8").splitlines() if st.ledger_f.exists() else []
    recs = [json.loads(x) for x in lines[pend["ledger_lines"]:] if x.strip()]
    cs = Counter(r["status"] for r in recs)
    new = [it for k, it in now.items() if k not in before]
    ext, conf = [], []
    for k, it in now.items():
        if k in before:
            b = before[k]
            if it["answer"] != b["answer"] or len(it["variants"]) > len(b["variants"]) or len(it["examples"]) > len(b["examples"]):
                ext.append((b, it))
            elif len(it["sources"]) > len(b["sources"]):
                conf.append(it)
    merged = [k for k in before if k not in now]
    doubts = [it for it in new + [x for _, x in ext] if "doubt" in it["flags"]]
    off = [it for it in new if "off_topic" in it["flags"]]
    books_read = sorted({r["book"] for r in recs})
    cov = json.loads((st.dir / "coverage.json").read_text(encoding="utf-8")) if (st.dir / "coverage.json").exists() else {}
    L = [f"# {st.domain} – batch {pend['n']}: {pend['label']}", "",
         f"_profile **{pend.get('profile', P['name'])}** · started {pend['started']} · finished {datetime.now():%Y-%m-%d %H:%M}_", "",
         "**This batch waits for your decision.** Read it, check a few items in Jan, then in the panel (step 5):",
         "**Approve the batch** → the next batch can start and these items go into the cards; or",
         "**Undo the batch** → everything this batch changed is taken back (edit the profile or the rules first, then run it again).", "",
         "## Summary", "",
         "| | |", "|---|---|",
         f"| Books read | {len(books_read)} |",
         f"| Parts (chunks) read | {cs['extracted'] + cs['confirmed'] + cs['no_knowledge']} · repeated text skipped {cs['duplicate']} · errors {cs['error']} |",
         f"| **New knowledge** (new items) | **{len(new)}** |",
         f"| Added to existing items | {len(ext)} |",
         f"| Only confirmed (already known) | {len(conf)} |",
         f"| Merged as the same knowledge | {len(merged)} |",
         f"| The model doubts | {len(doubts)} |",
         f"| Not about this domain (left out) | {len(off)} |",
         f"| Audit: parts fully covered | {cov.get('audit_complete_pct', '–')} % |", ""]
    if books_read:
        L += ["Books: " + " · ".join(f"`{Path(b).stem[:70]}`" for b in books_read), ""]
    L += ["## Check it in Jan", "", "Ask Jan these questions and compare the answer with the item (Local-Rag searches the full books):", ""]
    for it in [x for x in new if "off_topic" not in x["flags"]][:6]:
        L.append(f"- *Pretraži knjige:* {it['question']}  → item `{it['key']}`")
    L += ["", f"## New knowledge ({len(new)})", ""]
    by_t: Dict[str, List[dict]] = defaultdict(list)
    for it in new:
        by_t[it["topic"]].append(it)
    shown = 0
    for t in sorted(by_t):
        L += [f"### {t}", ""]
        for it in by_t[t]:
            if shown >= 400:
                break
            shown += 1
            flag = " ⚠ doubt" if "doubt" in it["flags"] else " ⛔ off-topic" if "off_topic" in it["flags"] else ""
            src = it["sources"][0] if it["sources"] else {}
            L += [f"- **`{it['key']}`** ({it['kind']}){flag}  ", f"  **{it['question']}**  ", f"  {it['answer']}  "]
            if it["examples"]:
                L.append(f"  `{it['examples'][0]['code'][:160].replace(chr(10), ' ⏎ ')}`  ")
            L.append(f"  <sub>{Path(src.get('book', '')).stem[:60]} · {src.get('heading', '')[:60]}</sub>")
        L.append("")
    if shown >= 400:
        L += [f"_… {len(new) - 400} more new items – see the pages._", ""]
    L += [f"## Added to existing knowledge ({len(ext)})", ""]
    for b, it in ext[:200]:
        add = it["variants"][-1]["answer"] if len(it["variants"]) > len(b["variants"]) else it["answer"]
        L += [f"- **`{it['key']}`** – before: {b['answer'][:160]}  ", f"  → added: {add[:200]}"]
    L += ["", f"## Only confirmed ({len(conf)})", "", ", ".join(f"`{it['key']}`" for it in conf[:300]) or "–", ""]
    L += [f"## The model doubts ({len(doubts)})", ""]
    for it in doubts[:150]:
        rv = it.get("review", {})
        L.append(f"- `{it['key']}` – {rv.get('problem', '')[:200]}  \n  suggested: {rv.get('correction', '')[:200]}")
    L += ["", f"## Not about this domain ({len(off)})", ""] + [f"- `{it['key']}` – {it['answer'][:120]}" for it in off[:100]]
    rd = st.dir / "review"
    rd.mkdir(exist_ok=True)
    f = rd / f"batch_{pend['n']:03d}.md"
    _atomic_write(f, "\n".join(L) + "\n")
    _atomic_write(st.dir / "batch_latest.md", "\n".join(L) + "\n")
    return f


def approve(domain: str) -> str:
    st = State(domain)
    b = _batches(st)
    pend = b.get("pending")
    if not pend:
        return f"🍶 {domain}: no batch waits for a decision."
    pend["decision"], pend["decided"] = "approved", datetime.now().isoformat(timespec="seconds")
    b["history"].append(pend)
    b["pending"] = None
    _save_batches(st, b)
    shutil.rmtree(st.dir / "_batch_snapshot", ignore_errors=True)
    return f"✅ {domain}: batch {pend['n']} ({pend['label']}) approved – the next batch can start; cards include it."


def reject(domain: str) -> str:
    st = State(domain)
    b = _batches(st)
    pend = b.get("pending")
    if not pend:
        return f"🍶 {domain}: no batch waits for a decision."
    snap = st.dir / "_batch_snapshot"
    for f in _SNAP_FILES:
        if f in pend.get("existed", []) and (snap / f).exists():
            shutil.copy2(snap / f, st.dir / f)
        elif (st.dir / f).exists():
            (st.dir / f).unlink()
    if st.ledger_f.exists():
        keep = st.ledger_f.read_text(encoding="utf-8").splitlines()[:pend["ledger_lines"]]
        _atomic_write(st.ledger_f, "".join(x + "\n" for x in keep))
    pend["decision"], pend["decided"] = "undone", datetime.now().isoformat(timespec="seconds")
    b["history"].append(pend)
    b["pending"] = None
    _save_batches(st, b)
    shutil.rmtree(snap, ignore_errors=True)
    return (f"↩ {domain}: batch {pend['n']} undone – the knowledge base is as it was before it. "
            f"Change the profile or the rules if needed and run the batch again.")


def run(domain: str, only: str = "", profile: str = "") -> None:
    if not (DOCS / domain).exists():
        raise SystemExit(f"❌ No domain '{domain}' in {DOCS}")
    st = State(domain)
    prof = use_profile(profile_for(domain, profile))
    say(f"🍶 Destileria · {domain} · profile {prof['name']} ({prof['title']}) · {datetime.now():%Y-%m-%d %H:%M} · "
        f"LLM {os.environ.get('JAN_API_URL', '(JAN_API_URL not set)')}")
    pend = _batches(st).get("pending")
    if pend and only in ("", "extract", "coverage", "cards"):
        raise SystemExit(f"⏸ {domain}: batch {pend['n']} ({pend['label']}) waits for your decision – read "
                         f"{st.dir / 'batch_latest.md'}, then approve it (--approve {domain}) or undo it (--undo {domain}).")
    batch = None
    if not only:
        names = batch_books(st)
        label = (f"sample of {SAMPLE} parts" if SAMPLE else
                 ", ".join(Path(n).stem[:50] for n in names) if names else "all remaining books")
        batch = start_batch(st, label)
        say(f"📦 batch {batch['n']}: {label}")
    try:
        _run_steps(st, domain, only, stop_before_cards=batch is not None)
    finally:
        st.save(True)                      # nothing read is lost on Ctrl+C / Stop
    if batch:
        f = batch_report(st, batch)
        say(f"\n📝 Review of this batch: {f}\n   ⏸ Read it, check a few items in Jan, then: Approve the batch (or Undo it).")
    say("\n" + status(domain))


def _run_steps(st: State, domain: str, only: str, stop_before_cards: bool = False) -> None:
    mp = None
    for s in STEPS:
        if only and s != only:
            continue
        if s == "cards" and stop_before_cards:
            say("\n===== cards: after you approve the batch (panel step 6) =====")
            continue
        say(f"\n===== {STEPS.index(s) + 1}/{len(STEPS)} {s.upper()} =====")
        if s == "extract":
            step_extract(st)
        elif s == "merge":
            step_merge(st)
        elif s == "review":
            step_review(st)
        elif s == "verify":
            step_verify(st)
        elif s == "docs":
            step_docs(st)
            step_merge(st)
            step_verify(st)
        elif s == "coverage":
            step_coverage(st)
            step_merge(st)
            step_review(st)
        elif s == "links":
            step_links(st)
        elif s == "write":
            mp = step_write(st)
        elif s == "cards":
            say("   " + step_cards(st, mp))


def main(args: List[str]) -> None:
    def val(flag: str) -> str:
        i = args.index(flag)
        if i + 1 >= len(args) or args[i + 1].startswith("--"):
            raise SystemExit(f"❌ {flag} needs a value")
        return args[i + 1]
    global SAMPLE
    profile = val("--profile") if "--profile" in args else ""
    global BOOKS_LIMIT
    if "--sample" in args:
        SAMPLE = max(1, int(val("--sample")))
    if "--books" in args:
        BOOKS_LIMIT = max(1, int(val("--books")))
    try:
        if "--profiles" in args:
            say(profiles_report())
        elif "--new-domain" in args:
            say(new_domain(val("--new-domain"), profile, "--new-profile" in args))
        elif "--mindmap" in args:
            dm = val("--mindmap")
            st = State(dm)
            use_profile(profile_for(dm))
            mp = {k: tuple(v) for k, v in (json.loads((st.dir / "topics.json").read_text(encoding="utf-8"))
                                            if (st.dir / "topics.json").exists() else {}).items()} or organise(st)
            f = write_mindmap(st, learning_order(st, mp), mp)
            say(f"🧠 mind map: {f}\n   In the panel: step 5 → Mind map (opens in its own window).")
        elif "--approve" in args:
            say(approve(val("--approve")))
        elif "--undo" in args:
            say(reject(val("--undo")))
        elif "--build-image" in args:
            say(build_image())
        elif "--status" in args:
            say(status(val("--status")))
        elif "--step" in args:
            i = args.index("--step")
            step, domain = args[i + 1], args[i + 2]
            if step not in STEPS:
                raise SystemExit(f"❌ step must be one of {STEPS}")
            run(domain, step, profile)
        elif "--run" in args:
            run(val("--run"), "", profile)
        else:
            say(__doc__)
    except KeyboardInterrupt:
        say("\n🛑 Stopped – everything done so far is saved; the next run continues.")
    except SystemExit:
        raise
    except Exception as e:
        say(f"❌ {type(e).__name__}: {e}")
        sys.exit(1)


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):        # Windows pipes/files are cp1252: never crash on emoji
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    main(sys.argv[1:])
