#!/usr/bin/env python3
"""
cite.py – on which page of the book is this passage? (for answers with "book, page" sources)

PDF books keep their page markers (<!-- page N -->) in the Markdown, so a passage found in the RAG database
can be traced back to its page without re-converting anything. EPUB/HTML books have no pages: then the
nearest heading is given instead.

  py app\\cite.py "<book file or part of its name>" "<passage text>"
Used by the Books MCP server (tool find_page) and by evaluate.py.
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import contextlib
import re
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent
ROOT = APP.parent if APP.name.lower() == "app" else APP
DOCS = ROOT / "Documents" if (ROOT / "Documents").exists() or not (ROOT / "Dokumenti").exists() else ROOT / "Dokumenti"
PAGE_RE = re.compile(r"^\s*(?:<!-- (?:page|strana) (\d+) -->|--- PAGE (\d+)(?: \(OCR\))? ---)\s*$", re.M)
HEAD_RE = re.compile(r"^#{1,4} +(.+)$", re.M)


def _norm(t: str) -> str:
    t = re.sub(r"<!--.*?-->", " ", t, flags=re.S)
    t = re.sub(r"[`*_>#|]", " ", t)
    return re.sub(r"\s+", " ", t).strip().lower()


def _words(t: str) -> set:
    return set(re.findall(r"[^\W\d_]{4,}|\d{2,}", t.lower()))


def _is_file(p: Path) -> bool:
    try:
        return p.is_file()
    except OSError:                                   # odd path from another computer: just "no"
        return False


def find_book(book: str, docs: Path = DOCS):
    """A path from the RAG database (any computer), a path relative to Documents, or part of the file name."""
    if not book:
        return None
    p = Path(book)
    if _is_file(p):
        return p
    parts = re.split(r"[\\/]", book)
    for i in range(len(parts)):                       # old absolute path -> the same file below Documents here
        if parts[i].lower() in ("documents", "dokumenti"):
            cand = docs.joinpath(*parts[i + 1:])
            if _is_file(cand):
                return cand
    cand = docs / book
    if _is_file(cand):
        return cand
    want = re.sub(r"[^a-z0-9]+", "", Path(parts[-1]).stem.lower())
    hits = [f for f in docs.rglob("*.md") if want and want in re.sub(r"[^a-z0-9]+", "", f.stem.lower())]
    return min(hits, key=lambda f: len(f.stem)) if hits else None


def page_for(book: str, passage: str, docs: Path = DOCS) -> dict:
    f = find_book(book, docs)
    if f is None:
        return {"ok": False, "error": f"book not found: {book}"}
    text = f.read_text(encoding="utf-8", errors="replace")
    rel = str(f.relative_to(docs)) if f.is_relative_to(docs) else f.name
    marks = [(m.start(), int(m.group(1) or m.group(2))) for m in PAGE_RE.finditer(text)]
    heads = [(m.start(), m.group(1).strip()) for m in HEAD_RE.finditer(text)]
    bounds = [0] + [st for st, _ in marks] + [len(text)]
    segs = [(bounds[j], bounds[j + 1]) for j in range(len(bounds) - 1) if bounds[j + 1] > bounds[j]]
    norms = [_norm(text[a:b]) for a, b in segs]
    q = _norm(passage)
    pos, how = -1, ""
    for n in (120, 70, 40):                          # exact: the start of the passage, shorter and shorter
        if len(q) < 20:
            break
        key = q[:n]
        for (a, b), nt in zip(segs, norms):
            i = nt.find(key)
            if i >= 0:
                pos, how = a + int(i / max(1, len(nt)) * (b - a)), "exact"
                break
        if pos >= 0:
            break
    if pos < 0:                                      # otherwise: the page whose words overlap most
        qw = _words(passage)
        scores = [len(qw & _words(nt)) for nt in norms]
        j = max(range(len(segs)), key=lambda x: scores[x]) if segs else 0
        if segs and qw and scores[j] >= max(3, len(qw) // 3):
            inside = [st for st, _ in heads if segs[j][0] <= st < segs[j][1]]
            pos, how = (inside[0] if inside else segs[j][0] + 1), "best match"
    if pos < 0:
        return {"ok": False, "book": rel, "error": "passage not found in the book"}
    page = next((pg for s, pg in reversed(marks) if s <= pos), None)
    head = next((h for s, h in reversed(heads) if s <= pos), "")
    return {"ok": True, "book": rel, "page": page, "pages": marks[-1][1] if marks else None,
            "heading": head[:120], "how": how}


def cite_text(r: dict) -> str:
    if not r.get("ok"):
        return f"❌ {r.get('error')}"
    name = re.sub(r"_+", " ", Path(r["book"]).stem)
    where = f"page {r['page']}" + (f" of {r['pages']}" if r.get("pages") else "") if r.get("page") else "no page numbers (EPUB/HTML)"
    return f"{name} – {where}" + (f" · section: {r['heading']}" if r.get("heading") else "") + f"  ({r['how']})"


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            _s.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    print(cite_text(page_for(sys.argv[1], sys.argv[2])))
