#!/usr/bin/env python3
"""
clean_md.py  -  cleanup of book Markdown files (code, headers, structure).

Used by books_mcp_server.py:
  * for NEW PDF books: pdf_page_text(page) – code is recognised by its FONT (Courier, *Mono, Consolas...)
    and indentation is reconstructed from the X coordinate -> exact code in ```python blocks
  * for ALL .md (new and old): clean_markdown(text) – no model:
      - page numbers, repeated headers/footers, watermarks (www.it-ebooks.info) -> removed
      - OCR garbage (covers) -> removed
      - hyphenated words ("ex-\\necutes", also with the typographic hyphen U+2010 of O'Reilly PDFs) and broken
        sentences -> joined; real compounds ("command-line", "built-in") keep their hyphen
      - typographic hyphens U+2010/U+2011 -> "-" (so a search for "command-line" finds them)
      - unmarked code -> ```python / ```text blocks
      - "Chapter 6 Title", "2.3. Heading" -> ## / ### headings
  * fix_code_blocks(text, llm) – sends ONLY broken Python code (lost indentation) to the model (Qwen)
    and accepts the result ONLY if the model changed nothing but whitespace/line breaks and the code
    parses afterwards (ast). So the model cannot invent anything. Then PEP 8 (black, if installed).
"""

from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import ast
import re
import textwrap
import warnings
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional, Tuple

VERSION = "v7"
MARKER = f"<!-- cleaned: {VERSION} -->"
MARKER_NO_LLM = f"<!-- cleaned: {VERSION} no-llm -->"      # broken code has not been through the model yet
MARKER_PREFIX = "<!-- cleaned:"
LEGACY_PREFIX = "<!-- sredjeno:"                                # files cleaned before the English renaming


def is_cleaned(head: str, version: str = "") -> bool:
    """Marker present (optionally of this rules version)? Recognises the old Serbian marker too."""
    if version:
        return f"cleaned: {version}" in head or f"sredjeno: {version}" in head
    return MARKER_PREFIX in head or LEGACY_PREFIX in head

# ---------------------------------------------------------------------------
#  PDF: page text with code recognised by font
# ---------------------------------------------------------------------------
_MONO_RE = re.compile(r"(mono|courier|consol|menlo|inconsolata|lucidaconsole|lucida console|code|"
                      r"typewriter|fixed|cmtt|sfmono|ubuntumono|firacode|andale|terminal|\btt\b)", re.I)


def _is_mono(span: dict) -> bool:
    return bool(span.get("flags", 0) & 8) or bool(_MONO_RE.search(span.get("font", "")))


def pdf_page_text(page) -> str:
    """Page text; lines in a monospace font become ``` blocks with reconstructed indentation."""
    d = page.get_text("dict", sort=True)
    rows: list = []   # (kind, text, x0, y0, height, char_width, x1)
    for b in d.get("blocks", []):
        if b.get("type") != 0:
            continue
        for ln in b.get("lines", []):
            spans = [s for s in ln.get("spans", []) if s.get("text", "")]
            if not spans:
                continue
            text = "".join(s["text"] for s in spans)
            if not text.strip():
                continue
            mono_chars = sum(len(s["text"].strip()) for s in spans if _is_mono(s))
            all_chars = sum(len(s["text"].strip()) for s in spans) or 1
            x0 = spans[0]["bbox"][0]
            # leading spaces inside the span itself
            lead = len(spans[0]["text"]) - len(spans[0]["text"].lstrip(" "))
            cw = 0.0
            for s in spans:
                t = s["text"]
                if _is_mono(s) and len(t) > 0:
                    cw = (s["bbox"][2] - s["bbox"][0]) / max(1, len(t))
                    break
            y0, y1 = ln["bbox"][1], ln["bbox"][3]
            kind = "code" if mono_chars / all_chars >= 0.8 else "text"
            x1 = spans[-1]["bbox"][2]
            # same visual line split by the PDF into two parts -> join (spaces by char width)
            if rows and rows[-1][0] == kind == "code" and abs(rows[-1][3] - y0) < 0.5 * max(1.0, y1 - y0) \
                    and x0 > rows[-1][6]:
                pk, pt, px0, py0, ph, pcw, px1 = rows[-1]
                c = cw or pcw or 5.0
                gap = max(1, int(round((x0 - px1) / c)))
                rows[-1] = (pk, pt.rstrip("\n") + " " * gap + text.lstrip(" "), px0, py0, ph, pcw or cw, x1)
                continue
            rows.append((kind, text if kind == "code" else text.strip(), x0 + lead * cw, y0, y1 - y0, cw, x1))
    out: List[str] = []
    i = 0
    while i < len(rows):
        kind = rows[i][0]
        if kind != "code":
            out.append(rows[i][1])
            i += 1
            continue
        j = i
        while j < len(rows) and rows[j][0] == "code":
            j += 1
        run = rows[i:j]
        # one short mono line inside prose = inline code, not a block
        if len(run) == 1 and len(run[0][1].strip()) < 25 and not re.match(r"\s*(>>>|\$|def |class |import )", run[0][1]):
            out.append(run[0][1].strip())
            i = j
            continue
        base = min(r[2] for r in run)
        cws = [r[5] for r in run if r[5] > 0]
        cw = sorted(cws)[len(cws) // 2] if cws else 5.0
        block: List[str] = []
        prev_y, prev_h = None, None
        for _, t, x0, y0, h, _, _ in run:
            if prev_y is not None and y0 - prev_y > 1.6 * (prev_h or h):
                block.append("")
            ind = max(0, int(round((x0 - base) / cw)))
            block.append(" " * ind + t.strip("\n").lstrip(" ").rstrip())
            prev_y, prev_h = y0, h
        lang = _guess_lang(block)
        out.append(f"```{lang}\n" + "\n".join(block) + "\n```")
        i = j
    return "\n".join(out)


# ---------------------------------------------------------------------------
#  Recognising code in plain text
# ---------------------------------------------------------------------------
_PY_START = re.compile(
    r"^\s*(import [\w.]+(\s+as \w+)?(\s*,\s*[\w.]+(\s+as \w+)?)*\s*(#.*)?$|"
    r"from [\w.]+ import [\w*, ()]+(\s+as \w+)?\s*(#.*)?$|"
    r"(async )?def \w+\s*\(|class \w+\s*[(:]|"
    r"(for|while|if|elif|with) .+:\s*(#.*)?$|else:\s*(#.*)?$|try:\s*(#.*)?$|except\b[^.]*:\s*(#.*)?$|finally:\s*$|"
    r"(return|yield|raise|assert)\b|pass\s*$|break\s*$|continue\s*$|await |"
    r"@[\w.]+(\(.*\))?\s*$|print\(|>>> |\.\.\. |[A-Za-z_][\w.\[\]'\"]*\s*(\+|-|\*|/)?=\s*\S)")
_SHELL = re.compile(r"^\s*(\$ |C:\\>|PS [A-Z]:\\|pip install|python3? |pytest\b|git \w)")
_PROSE_END = re.compile(r"[.!?]['\")\]]?\s*$")


_PDF_MODE = False      # True for .md split into "one word per line" (there "# ..." is a code comment, not a heading)


def _is_comment(line: str) -> bool:
    return line.lstrip().startswith("#") and _code_score(line) == 1


def _next_code(lines: List[str], i: int, look: int = 3) -> bool:
    for k in range(i + 1, min(len(lines), i + 1 + look)):
        if not lines[k].strip() or _is_comment(lines[k]):
            continue
        return _code_score(lines[k]) >= 2
    return False


def _code_score(line: str) -> int:
    s = line.rstrip()
    if not s.strip():
        return 0
    if _SHELL.match(s):
        return 2
    if s.lstrip().startswith((">>>", "...")) and len(s) < 120:
        return 2
    if s.lstrip().startswith("#") and (_PDF_MODE or not re.match(r"#{1,6} [A-Z0-9]", s)):
        return 1                      # Python comment (but not a markdown heading)
    if _PDF_MODE and re.fullmatch(r"\s*(\"\"\"|\'\'\'|\"|\')[^\n]*\1\s*,?", s) and len(s) < 160:
        return 1                      # line that is only a string / docstring
    words = re.findall(r"[A-Za-z]{2,}", s)
    sym = sum(c in "()[]{}=:._,'\"+-*/<>%" for c in s)
    if _PY_START.match(s):
        st = s.strip()
        # a sentence that happens to start with "for"/"if"/"return"/"x = ..." is not code
        if re.match(r"(for|while|if|elif|with) ", st) and len(words) > 5 and not re.search(r"[()\[\]_.'\"=]", st):
            return 0
        if re.match(r"(return|yield|raise|assert)\b", st) and len(words) > 6 and not re.search(r"[()\[\]_.=]", st):
            return 0
        if re.match(r"[A-Za-z_][\w.\[\]'\"]*\s*(\+|-|\*|/)?=\s*\S", st) and len(words) > 8 and sym < 4:
            return 0
        if len(words) > 10 and _PROSE_END.search(s) and sym < 4:
            return 0
        return 2
    if len(s) - len(s.lstrip()) >= 4 and sym >= 2 and len(words) <= 10:
        return 1
    if sym / max(1, len(s)) > 0.18 and len(words) <= 6:
        return 1
    return 0


def _guess_lang(lines: List[str]) -> str:
    txt = "\n".join(lines)
    if re.search(r"^\s*(\$ |pip |git |C:\\>)", txt, re.M) and not re.search(r"^\s*(def|class|import) ", txt, re.M):
        return "bash"
    if re.search(r"(^|\n)\s*(def |class |import |from \w|print\(|for .+:|if .+:|>>> )", txt):
        return "python"
    return "text"


_PAGE_RE = re.compile(r"^\s*(<!-- (?:page|strana) \d+ -->|--- PAGE \d+( \(OCR\))? ---)\s*$")


def strip_listing_numbers(lines: List[str]) -> Tuple[List[str], int]:
    """Code with line numbers ("1 width = 23", "2 height = 17", ...) -> without numbers, indentation kept."""
    out = list(lines)
    n, i, fixed = len(lines), 0, 0
    num = re.compile(r"^\s*(\d{1,3})(?: (.*))?$")
    while i < n:
        m = num.match(lines[i])
        if not m or int(m.group(1)) not in (0, 1):
            i += 1
            continue
        j, expect, run = i, int(m.group(1)), []
        while j < n:
            mm = num.match(lines[j])
            if mm and int(mm.group(1)) == expect:
                run.append((j, mm.group(2) or ""))
                expect += 1
                j += 1
            elif not lines[j].strip() and j + 1 < n and (num.match(lines[j + 1]) or None) and \
                    int(num.match(lines[j + 1]).group(1)) == expect:
                j += 1
            else:
                break
        if len(run) >= 3 and sum(1 for _, t in run if t.strip()) >= 2 and \
                any(_code_score(t) >= 2 or re.search(r"[=()\[\]:]", t) for _, t in run):
            for k, t in run:
                out[k] = t
            fixed += len(run)
            i = j
        else:
            i += 1
    return out, fixed


def _closes_soon(lines: List[str], j: int, limit: int = 60) -> bool:
    """Does a triple-quote string opened on line j close within the next `limit` lines (otherwise it is an OCR error)?"""
    for k in range(j + 1, min(len(lines), j + 1 + limit)):
        if lines[k].strip().startswith("```"):
            return False
        if len(re.findall(r'"""|\'\'\'', lines[k])) % 2 == 1:
            return True
    return False


def fence_code(lines: List[str]) -> List[str]:
    """Wraps runs of code lines (outside existing ``` blocks) into ``` blocks."""
    out: List[str] = []
    i, n = 0, len(lines)
    in_fence = False
    while i < n:
        ln = lines[i]
        if ln.strip().startswith("```"):
            in_fence = not in_fence
            out.append(ln)
            i += 1
            continue
        if in_fence or (_code_score(ln) < 2 and not (_PDF_MODE and _is_comment(ln) and _next_code(lines, i))):
            out.append(ln)
            i += 1
            continue
        # collect the run: code lines; empty lines and page markers in between are allowed
        j, last_code, pend_markers = i, i, []
        open_str = False                                  # open """ / ''' string (docstring) -> everything up to the close is code
        while j < n:
            s = lines[j]
            if s.strip().startswith("```"):
                break
            odd = len(re.findall(r'"""|\'\'\'', s)) % 2 == 1
            if open_str or (odd and (_code_score(s) >= 1 or j > i) and _closes_soon(lines, j)):
                if odd:
                    open_str = not open_str
                last_code = j
                j += 1
                continue
            if _PAGE_RE.match(s):
                pend_markers.append(s)
                j += 1
                continue
            sc = _code_score(s)
            if sc >= 1:
                last_code = j
                j += 1
                continue
            if not s.strip() and j + 1 < n and _code_score(lines[j + 1]) >= 1:
                j += 1
                continue
            # short line that is part of the code (e.g. ')' or 'else')
            if s.strip() in (")", "]", "}", "):", "],", "},") or re.fullmatch(r"\s+\S{1,20}", s or "x"):
                last_code = j
                j += 1
                continue
            break
        block = [s for s in lines[i:last_code + 1] if not _PAGE_RE.match(s)]
        markers = [s for s in lines[i:last_code + 1] if _PAGE_RE.match(s)]
        nonempty = [s for s in block if s.strip()]
        real = [x for x in nonempty if x.strip() not in (">>>", "...", "$")]
        if len(real) >= 2 or (real and re.match(r"\s*(>>> \S|\$ \S|def |class |import |from )", real[0])):
            while block and not block[-1].strip():
                block.pop()
            out.append(f"```{_guess_lang(block)}")
            out.extend(block)
            out.append("```")
            out.extend(markers)
        else:
            out.extend(lines[i:last_code + 1])
        i = last_code + 1
    if in_fence:
        out.append("```")
    return out


# ---------------------------------------------------------------------------
#  Page cleanup: headers, numbers, watermarks, OCR garbage
# ---------------------------------------------------------------------------

def _split_pages(text: str) -> List[List[str]]:
    pages: List[List[str]] = [[]]
    for ln in text.split("\n"):
        if _PAGE_RE.match(ln):
            pages.append([ln])
        else:
            pages[-1].append(ln)
    return pages


def _norm_hf(s: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", s.strip().lower()))


def _is_ocr_garbage(lines: List[str]) -> bool:
    """A page is OCR garbage if most words are GARBLED (e.g. 'ES MarR eR a ®ã').
    Code (width = 23, print(area), # <class 'int'>) and numbers are NOT garbage."""
    body = [l for l in lines if not _PAGE_RE.match(l)]
    if sum(1 for l in body if _code_score(l) >= 1) >= 3:
        return False                                   # a page with code is never garbage
    toks = re.findall(r"\S+", " ".join(body))
    if len(toks) < 3 or len(toks) > 250:
        return False
    bad = 0
    for t in toks:
        w = t.strip(".,;:!?()[]{}\"'«»“”‘’-")
        if not w or re.fullmatch(r"[\d.,:%/+-]+", w):          # numbers are fine
            continue
        if re.search(r"[=()\[\]{}#_<>*/\\]", t):               # code characters are fine
            continue
        if re.fullmatch(r"[A-Za-z][a-z]+|[A-Z]{2,}|[A-Z][a-z]*(['’][a-z]+)?|[a-z]{1,2}", w) and \
                (len(w) >= 3 or w.lower() in _SHORT_WORDS):
            continue
        bad += 1                                        # mixed case (MarR), non-ASCII garbage, fragments
    return bad / len(toks) > 0.5


_SHORT_WORDS = {"a", "i", "an", "as", "at", "be", "by", "do", "go", "he", "if", "in", "is", "it", "me", "my", "no",
                "of", "on", "or", "so", "to", "up", "us", "we", "id", "os", "io", "ok"}


def strip_headers(text: str) -> Tuple[str, Dict[str, int]]:
    pages = _split_pages(text)
    stats = Counter()
    if len(pages) < 4:
        return text, dict(stats)
    edge: Counter = Counter()
    anywhere: Counter = Counter()
    for p in pages:
        body = [l for l in p if l.strip() and not _PAGE_RE.match(l)]
        for l in body[:3] + body[-3:]:
            edge[_norm_hf(l)] += 1
        for l in set(_norm_hf(l) for l in body if len(l.strip()) < 70):
            anywhere[l] += 1
    np_ = len(pages)
    rep_edge = {k for k, c in edge.items() if c >= max(3, np_ * 0.15) and len(k) < 90 and not k.startswith("```")}
    rep_any = {k for k, c in anywhere.items() if c >= max(4, np_ * 0.3) and len(k) < 70 and not k.startswith("```")}
    out_pages = []
    for pi, p in enumerate(pages):
        # cover: first page with little text (the title is already in the "# title" header)
        if pi <= 1 and p and _PAGE_RE.match(p[0]) and re.search(r"(page|strana|PAGE) 1\b", p[0]):
            words = sum(len(re.findall(r"[A-Za-z]{2,}", l)) for l in p[1:])
            if words < 80:
                stats["cover"] += 1
                out_pages.append([p[0]])
                continue
        body_idx = [i for i, l in enumerate(p) if l.strip() and not _PAGE_RE.match(l)]
        edge_idx = set(body_idx[:3] + body_idx[-3:])
        new = []
        for i, l in enumerate(p):
            s = l.strip()
            k = _norm_hf(l)
            if s.startswith("```"):
                new.append(l)                      # code fences are never removed
                continue
            if i in edge_idx and (re.fullmatch(r"[\divxlcIVXLC]{1,6}", s) or k in rep_edge
                                  or (len(s) < 80 and re.fullmatch(r"(.{3,70}\|\s*\d{1,4}|\d{1,4}\s*\|.{3,70})", s))
                                  or (edge[k] >= 3 and "#" in k and len(s) < 80 and not _code_score(l))
                                  or (edge[k] >= 4 and len(s) < 60 and not re.search(r"[.!?]$", s) and not _code_score(l))):
                stats["headers"] += 1
                continue
            if s and k in rep_any and not _code_score(l):
                stats["watermarks"] += 1
                continue
            new.append(l)
        if _is_ocr_garbage(new):
            stats["ocr_garbage_pages"] += 1
            new = [l for l in new if _PAGE_RE.match(l)]
        out_pages.append(new)
    return "\n".join(l for p in out_pages for l in p), dict(stats)


_BULLET = re.compile(r"^\s*[•▪■◦●\u2022\u25aa\u25cf\uf0b7\uf0a7·]\s*")
_LISTY = re.compile(r"^\s*([-*+]\s|\d{1,2}[.)]\s|[a-z][.)]\s)")


class _LinePred:
    """Safe (linear) line check – no regexes that can "get stuck" (catastrophic backtracking)."""

    def __init__(self, fn):
        self.fn = fn

    def match(self, s: str) -> bool:
        s = s.strip()
        return 0 < len(s) <= 250 and bool(self.fn(s))


def _is_index_line(s: str) -> bool:
    # "lists, 96, 240-245"  or  "scope, see namespaces"
    if s[0] in "0123456789#`<|":
        return False
    return bool(re.fullmatch(r"[^,]{1,90}(?:,\s*\d{1,4}(?:\s*[–-]\s*\d{1,4})?)+\.?", s)
                or re.fullmatch(r"[^,]{1,90},\s*see(?: also)?\s[^,]{1,90}", s, re.I))


def _is_toc_line(s: str) -> bool:
    # "Invoking the Interpreter . . . . . 23", "Lists ........ 45", "2.3 Lists      45", and dot leaders without a number
    if re.search(r"(?:\.\s?){4,}\s*[\dxivlcXIVLC]{1,4}$", s) or re.search(r"(?:\.\s?){8,}$", s):
        return True
    return len(s) < 120 and bool(re.match(r"(?:\d{1,2}(?:\.\d{1,2})*\.?\s+)?[A-Z]", s)) and bool(re.search(r"\S\s{2,}\d{1,4}$", s))


_IDX = _LinePred(_is_index_line)
_TOC = _LinePred(_is_toc_line)
_BOILER = re.compile(r"(all rights reserved|^\s*isbn[\s:-]|library of congress|printed in the united states|"
                     r"no part of this (book|publication) may be|trademarks? of|while (every precaution|the publisher)|"
                     r"download the example code|errata|piracy:|get in touch|^\s*www\.[\w.-]+\.(com|org|info)\s*$|"
                     r"packt\.com|oreilly\.com/(catalog|safari)|for more information about our books)", re.I)


def strip_front_back(lines: List[str]) -> Tuple[List[str], Counter]:
    """Removes the index (end of book), table of contents (start) and copyright/ads. Code is never touched."""
    st: Counter = Counter()
    n = len(lines)
    in_f = False
    code = [False] * n
    for i, l in enumerate(lines):
        if l.strip().startswith("```"):
            in_f = not in_f
            code[i] = True
        else:
            code[i] = in_f
    drop = [False] * n

    def region(pattern, lo, hi, win, need, max_len):
        idx = [i for i in range(lo, hi) if lines[i].strip() and not _PAGE_RE.match(lines[i]) and not code[i]]
        hit = [1 if pattern.match(lines[i]) else 0 for i in idx]       # every line is checked only once
        cur = sum(hit[:win])
        for k in range(0, max(0, len(idx) - win + 1)):
            if k:
                cur += hit[k + win - 1] - hit[k - 1]
            if cur >= need * win:
                for m in range(k, k + win):          # in a dense region matches and short index "headings" are removed
                    s_ = lines[idx[m]].strip()
                    titleish = (len(s_) < max_len and not s_.endswith((".", "!", "?", ":", ",", ")"))
                                and (s_[:1].isupper() or s_[:1].isdigit()) and _code_score(lines[idx[m]]) == 0
                                and not re.search(r"[#=(){}\[\]]|^\s*\d+\s+\S", lines[idx[m]]))
                    if hit[m] or titleish or re.fullmatch(r"[\dxivlc]{1,4}", s_, re.I):
                        drop[idx[m]] = True

    region(_IDX, int(n * 0.7), n, 30, 0.45, 50)       # index: last 30% of the book
    region(_TOC, 0, int(n * 0.15), 15, 0.5, 70)       # table of contents: first 15% of the book
    _toc_title = _LinePred(lambda s_: len(s_) <= 75 and not re.search(r"[=()#\[\]{}:'\"<>*/+]", s_)
                           and (bool(re.match(r"(?:chapter|part)\s", s_, re.I))
                                or (s_[0].isupper() and not any(ch in s_ for ch in ".!?"))
                                or bool(re.match(r"\d{1,2}(?:\.\d{1,2})*\.?\s+[A-Z]", s_))))
    region(_toc_title, 0, int(n * 0.15), 25, 0.9, 75)  # table of contents without page numbers (long run of short titles)
    for i, l in enumerate(lines):
        if not code[i] and not drop[i] and len(l) < 300 and _BOILER.search(l):
            drop[i] = True
            st["copyright_ads"] += 1
    for i in range(n):
        if drop[i]:
            if i >= n * 0.7:
                st["index_lines"] += 1
            elif i < n * 0.15:
                st["toc_lines"] += 1
    return [l for i, l in enumerate(lines) if not drop[i]], st


def join_prose(lines: List[str]) -> List[str]:
    """Joins hyphenated words and broken sentences into paragraphs (empty line between paragraphs) – outside code only."""
    widths = sorted(len(l.strip()) for l in lines if len(l.strip()) > 40 and _code_score(l) == 0)
    full = widths[int(len(widths) * 0.6)] if widths else 75          # typical length of a full line
    out: List[str] = []
    in_fence = False

    def plain(x: str) -> bool:
        st = x.strip()
        return bool(st) and not st.startswith(("```", "#", "<!--", "|", ">", "![")) and not _PAGE_RE.match(x) \
            and not _LISTY.match(x) and _code_score(x) == 0

    for ln in lines:
        if ln.strip().startswith("```"):
            in_fence = not in_fence
            out.append(ln)
            continue
        if in_fence:
            out.append(ln)
            continue
        ln = _BULLET.sub("- ", ln.rstrip())
        if not out or not ln.strip() or _PAGE_RE.match(ln):
            out.append(ln)
            continue
        prev = out[-1]
        if plain(prev) and (plain(ln) or (_LISTY.match(ln) is None and ln.strip() and _code_score(ln) == 0
                                          and not ln.lstrip().startswith(("#", "```", "<!--", "|", ">", "![")))):
            p = prev.rstrip()
            if re.search(r"[A-Za-z]-$", p) and re.match(r"\s*[a-z]", ln):          # hyphenated word
                a, b = re.search(r"([A-Za-z]+)-$", p).group(1), re.match(r"\s*([a-z]+)", ln).group(1)
                keep = f"{a}-{b}".lower() in _COMPOUNDS                              # "built-\nin" stays "built-in"
                out[-1] = p if keep else p[:-1]
                out[-1] += ln.lstrip()
                continue
            if len(p) < 0.5 * full and len(ln.strip()) < 0.5 * full:              # run of short lines (program output, menu)
                out.append(ln)
                continue
            ends_sentence = re.search(r"[.!?:;\"”’)]$", p)
            if not ends_sentence or re.match(r"\s*[a-z(\"“‘,]", ln):              # the sentence continues
                out[-1] = p + " " + ln.lstrip()
                continue
            if len(prev.strip()) >= 0.85 * full and not re.match(r".*:$", p):     # full line -> same paragraph
                out[-1] = p + " " + ln.lstrip()
                continue
            out.append("")                                                         # end of paragraph
        elif _LISTY.match(prev) and not _LISTY.match(ln) and re.match(r"\s*[a-z(]", ln) and _code_score(ln) == 0:
            p = prev.rstrip()                                                      # continuation of a list item
            out[-1] = (p[:-1] + ln.lstrip()) if re.search(r"[A-Za-z]-$", p) else (p + " " + ln.lstrip())
            continue
        elif _LISTY.match(ln) and plain(prev):
            out.append("")
        out.append(ln)
    return out


def tidy_blocks(lines: List[str]) -> List[str]:
    """Empty line around headings and ``` blocks, no multiple empty lines."""
    out: List[str] = []
    in_fence = False
    for ln in lines:
        st = ln.strip()
        opening = st.startswith("```") and not in_fence
        if (opening or (st.startswith("#") and not in_fence)) and out and out[-1].strip():
            out.append("")
        out.append(ln)
        if st.startswith("```"):
            in_fence = not in_fence
            if not in_fence:
                out.append("")
        elif st.startswith("#") and not in_fence:
            out.append("")
    res: List[str] = []
    for ln in out:
        if not ln.strip() and res and not res[-1].strip():
            continue
        res.append(ln)
    return res


_H1 = re.compile(r"^\s*(chapter|poglavlje)\s+(\d+|[ivxlc]+)\b[\s:.\-–]*(.{0,70})$", re.I)
_HN = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){1,3})\.?\s+([A-Z][^.!?]{2,70})$")


def add_headings(lines: List[str]) -> List[str]:
    out, in_fence = [], False
    for ln in lines:
        if ln.strip().startswith("```"):
            in_fence = not in_fence
        if not in_fence and not ln.startswith("#"):
            m = _H1.match(ln)
            if m and len(ln.strip()) < 80:
                title = m.group(3).strip()
                out.append(f"## Chapter {m.group(2)}" + (f": {title}" if title else ""))
                continue
            m = _HN.match(ln)
            if m and _code_score(ln) == 0:
                depth = m.group(1).count(".") + 2
                out.append("#" * min(depth, 4) + f" {m.group(1)} {m.group(2).strip()}")
                continue
        out.append(ln)
    return out


_SMART = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'", "−": "-", "–": "-", "×": "*", "…": "..."})


def merge_split_blocks(lines: List[str]) -> Tuple[List[str], int]:
    """Merges ```python blocks separated only by a page break (code split across two pages)."""
    def close_of(i: int) -> int:
        j = i + 1
        while j < len(lines) and not re.match(r"^\s*```\s*$", lines[j]):
            j += 1
        return j

    out: List[str] = []
    merged, i, n = 0, 0, len(lines)
    while i < n:
        if not re.match(r"^\s*```(python|py)\s*$", lines[i]):
            out.append(lines[i])
            i += 1
            continue
        c = close_of(i)
        if c >= n:
            out.extend(lines[i:])
            break
        body = lines[i + 1:c]
        markers: List[str] = []
        while True:
            k, between = c + 1, []
            while k < n and (not lines[k].strip() or _PAGE_RE.match(lines[k])):
                between.append(lines[k])
                k += 1
            if k >= n or not re.match(r"^\s*```(python|py)?\s*$", lines[k]) or not any(_PAGE_RE.match(x) for x in between):
                break
            c2 = close_of(k)
            if c2 >= n:
                break
            nxt = lines[k + 1:c2]
            first = next((x for x in nxt if x.strip()), "")
            last = next((x for x in reversed(body) if x.strip()), "")
            if not (first[:1] in (" ", "\t") or re.search(r"[:,(\[{\\]\s*(#.*)?$", last)):
                break
            body = body + nxt
            markers += [x for x in between if _PAGE_RE.match(x)]
            merged += 1
            c = c2
        out.append(lines[i])
        out.extend(body)
        out.append(lines[c])
        out.extend(markers)
        i = c + 1
    return out, merged


_CONT_END = ("↩", "➥", "⤶", "⏎", "\u21b5")
_CONT_START = ("↪", "➥", "\u21b3")


def _python_preclean(body: List[str]) -> Tuple[List[str], List[str]]:
    """Deterministic cleanup of a Python block: Jupyter prompt/output, line-continuation arrows,
    a string broken onto the next line. Returns (code, jupyter_output)."""
    code: List[str] = []
    outputs: List[str] = []
    for b in body:
        m = re.match(r"^\s*In\s*\[\s*\d*\s*\]:\s?(.*)$", b)
        if m:
            code.append(m.group(1))
            continue
        m = re.match(r"^\s*(?:Out\s*)?\[\s*\d+\s*\]:\s?(.*)$", b)
        if m:
            if m.group(1).strip():
                outputs.append(m.group(1))
            continue
        code.append(b)
    # line-continuation arrows
    joined: List[str] = []
    for b in code:
        st = b.strip()
        if joined and st.startswith(_CONT_START):
            joined[-1] = joined[-1].rstrip() + " " + st.lstrip("".join(_CONT_START)).strip()
            continue
        if joined and joined[-1].rstrip().endswith(_CONT_END):
            joined[-1] = joined[-1].rstrip().rstrip("".join(_CONT_END)).rstrip() + " " + st
            continue
        joined.append(b)
    # string broken onto the next line (page width): join while the "unterminated string" error moves forward
    for _ in range(30):
        txt = "\n".join(joined)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                ast.parse(textwrap.dedent(txt))
                break
            except SyntaxError as e:
                if not re.search(r"unterminated (f-)?string literal", str(e.msg)) or not e.lineno:
                    break
                k = e.lineno - 1
                if k + 1 >= len(joined) or not joined[k + 1].strip():
                    break
                joined[k] = joined[k].rstrip() + " " + joined[k + 1].strip()
                del joined[k + 1]
            except Exception:
                break
    return joined, outputs


def _fix_quotes(body: List[str]) -> List[str]:
    """Typographic quotes -> ASCII, but an apostrophe between letters (Don’t) stays ’ if ASCII would break the string."""
    full = [b.translate(_SMART).rstrip() for b in body]
    keep_apos = [_translate_keep_apos(b) for b in body]
    if _parses("\n".join(full)) is None:
        return full
    if _parses("\n".join(keep_apos)) is None:
        return keep_apos
    return keep_apos if any(re.search(r"[A-Za-z]’[A-Za-z]", b) for b in body) else full


def _translate_keep_apos(line: str) -> str:
    tmp = re.sub(r"(?<=[A-Za-z])’(?=[A-Za-z])", "\x00", line)
    return tmp.translate(_SMART).replace("\x00", "’").rstrip()


def fix_fence_langs(lines: List[str]) -> List[str]:
    """``` without a language gets python/bash/text; in Python code typographic quotes -> ASCII."""
    out = list(lines)
    i = 0
    while i < len(out):
        m = re.match(r"^(\s*)```\s*([\w+-]*)\s*$", out[i])
        if not m:
            i += 1
            continue
        j = i + 1
        while j < len(out) and not re.match(r"^\s*```\s*$", out[j]):
            j += 1
        if j >= len(out):
            break
        body = out[i + 1:j]
        lab = re.compile(r"^\s*(code|output|example|result|listing\s*[\d.\-]*|izlaz|primer)s?\s*:?\s*$", re.I)
        tail = []
        while body and lab.match(body[-1]):                    # "Code:" / "Output:" at the end of a block -> moved out of the block
            tail.insert(0, body.pop())
        head = []
        while body and lab.match(body[0]):
            head.append(body.pop(0))
        if head or tail:
            out[i:j + 1] = head + [out[i]] + body + [out[j]] + tail
            i += len(head)
            j = i + len(body) + 1
        lang = m.group(2).lower() or _guess_lang(body)
        if lang in ("py", "python3", "pycon", "ipython"):
            lang = "python"
        out[i] = f"{m.group(1)}```{lang}"
        if lang == "python" and any("\\_" in b for b in body):
            body = [re.sub(r"\\([_*\[\]#`<>~|])", r"\1", b) for b in body]   # Markdown escape (char\_set -> char_set)
        if lang == "python":
            body, out_lines = _python_preclean(body)
            if out_lines:                                   # Jupyter output -> separate text block after the code
                out[j + 1:j + 1] = ["", "```text"] + out_lines + ["```"]
        if lang == "python":
            out[i + 1:j] = _fix_quotes([re.sub(r"^(\s*)(>>>|\.\.\.)(?=\S)", r"\1\2 ", b) for b in body])
        i = j + 1
    return out


_WL = re.compile(r"^ [^ ]")


def _word_lines_page(lines: List[str]) -> bool:
    """A page where the PDF was extracted as one word per line (the line starts with one space)."""
    ne = [l for l in lines if l.strip()]
    if len(ne) < 15:
        return False
    hits = sum(1 for l in ne if _WL.match(l) and len(l.split()) <= 3)
    return hits >= 0.4 * len(ne)


def unbreak_word_lines(text: str) -> Tuple[str, int]:
    """'These\n code\n snippets\n demonstrate' -> 'These code snippets demonstrate'.
    Only on pages where most lines look like this (normal books and indented code are not touched)."""
    lines = text.split("\n")
    ne = [l for l in lines if l.strip()]
    if len(ne) < 50 or sum(1 for l in ne if _WL.match(l) and len(l.split()) <= 3) < 0.3 * len(ne):
        return text, 0                    # normal book – do not touch
    # page boundaries
    bounds, start = [], 0
    for i, l in enumerate(lines):
        if l.startswith("<!-- page "):
            bounds.append((start, i)); start = i
    bounds.append((start, len(lines)))
    out: List[str] = []
    joined = 0
    for a, b in bounds:
        page = lines[a:b]
        if not _word_lines_page(page):
            out.extend(page); continue
        for l in page:
            if _WL.match(l) and out and out[-1].strip() and not out[-1].startswith("<!--"):
                prev = out[-1].rstrip()
                if prev.endswith("\u00ad"):
                    out[-1] = prev[:-1] + l.strip()
                else:
                    out[-1] = prev + " " + l.strip()
                joined += 1
            elif not l.strip():
                out.append("")
            else:
                out.append(l.rstrip())
    return "\n".join(out), joined


_COMPOUNDS: set = set()          # hyphenated words that appear inside a line in this book (real compounds)


def fix_hyphens(text: str) -> Tuple[str, int]:
    """O'Reilly-style PDFs use the typographic hyphen U+2010; a word broken at the line end then shows up as
    "per‐ sonal" or "per‐\nsonal". Joins those (keeping the hyphen of real compounds seen elsewhere in the book)
    and turns every remaining U+2010/U+2011 into "-" so search and code work."""
    global _COMPOUNDS
    _COMPOUNDS = {m.group(0).lower().replace("\u2010", "-").replace("\u2011", "-")
                  for m in re.finditer(r"[A-Za-z]+[-\u2010\u2011][A-Za-z]+", text)}
    n = 0

    def join(m):
        nonlocal n
        a, b = m.group(1), m.group(2)
        if f"{a}-{b}".lower() in _COMPOUNDS:
            return f"{a}-{b}"
        n += 1
        return a + b
    text = re.sub(r"([A-Za-z]+)[\u2010\u2011](?:[ \t]+|[ \t]*\n[ \t]*)([a-z]+)", join, text)
    return text.replace("\u2010", "-").replace("\u2011", "-"), n


# PDFs typeset with the "Symbol" font put Greek letters and math signs into the private-use area U+F020–U+F0FF
# (U+F000 + the Symbol-font code). Mapped back to real characters (Adobe Symbol encoding); bracket pieces dropped.
_SYMBOL = dict(zip(range(0xF020, 0xF100), (
    " !∀#∃%&∋()∗+,−./0123456789:;<=>?"
    "≅ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ[∴]⊥_"
    "‾αβχδεφγηιϕκλμνοπθρστυϖωξψζ{|}∼\x00"
    + "\x00" * 32 +
    "€ϒ′≤⁄∞ƒ♣♦♥♠↔←↑→↓°±″≥×∝∂•÷≠≡≈…⏐⎯↵"
    "ℵℑℜ℘⊗⊕∅∩∪⊃⊇⊄⊂⊆∈∉∠∇®©™∏√⋅¬∧∨⇔⇐⇑⇒⇓"
    "◊〈®©™∑\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00〉∫⌠\x00⌡\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00")))
_MOJI = re.compile(r"â€|Ã[\u00a0-\u00bf]|Â[\u00a0-\u00bf]")
_PRIVATE = re.compile("[\ue000-\uf8ff]")
_SPACED = re.compile(r"(?<![A-Za-z])(?:[A-Za-z] ){3,}[A-Za-z](?![A-Za-z])")
_ASCII_BROKEN = re.compile(r"\b([A-Za-z]{2,})- ([a-z]{2,})\b")
_NOT_BROKEN_AFTER = {"and", "or", "to", "the", "of", "in", "as", "vs", "nor", "but", "than", "versus"}


def light_fixes(text: str) -> Tuple[str, Dict[str, int]]:
    """Character-level fixes that are safe on any text, also on books cleaned earlier (no LLM, no re-clean):
    typographic hyphens, soft hyphens and zero-width characters, mojibake (with ftfy if installed), icon-font
    characters (Symbol-font Greek/math mapped back, other icons dropped), "����" dot leaders, letter-spaced words
    ("S U M M A R Y") and words broken as "confer- ence"."""
    st: Dict[str, int] = {}
    text, n = fix_hyphens(text)
    if n:
        st["hyphenated_words_joined"] = n
    n = sum(text.count(c) for c in ("\u00ad", "\u200b", "\u200c", "\u2060", "\ufeff"))
    if n:
        for c in ("\u00ad", "\u200b", "\u200c", "\u2060", "\ufeff"):
            text = text.replace(c, "")
        st["invisible_chars_removed"] = n
    if _MOJI.search(text):
        try:
            import ftfy
            paras = text.split("\n\n")
            fixed = [ftfy.fix_encoding(x) if _MOJI.search(x) else x for x in paras]
            n = sum(1 for a, b in zip(paras, fixed) if a != b)
            if n:
                text = "\n\n".join(fixed)
                st["mojibake_paragraphs_fixed"] = n
        except ImportError:
            pass
    n = len(_PRIVATE.findall(text))
    if n:
        text = _PRIVATE.sub(lambda m: _SYMBOL.get(ord(m.group(0)), "").replace("\x00", ""), text)
        st["symbol_font_chars_fixed"] = n
    n = len(re.findall("\ufffd{3,}", text))
    if n:                                              # "Preface����������" = dot leaders of a table of contents
        text = re.sub(" ?\ufffd{3,} ?", " … ", text)
        st["dot_leaders_fixed"] = n
    prose_part = re.sub(r"```.*?```", " ", text, flags=re.S)
    vocab = Counter(w.lower() for w in re.findall(r"[A-Za-z]{3,}", prose_part))
    k = 0

    def spaced(m):
        nonlocal k
        w = m.group(0).replace(" ", "")
        if vocab.get(w.lower(), 0) >= (1 if w.isupper() else 2):        # "S U M M A R Y" when "summary" is a word here
            k += 1
            return w
        return m.group(0)

    def broken(m):
        nonlocal k
        a, b = m.group(1), m.group(2)
        if b.lower() in _NOT_BROKEN_AFTER or f"{a}-{b}".lower() in _COMPOUNDS or vocab.get((a + b).lower(), 0) < 1:
            return m.group(0)
        k += 1
        return a + b
    parts = re.split(r"(```.*?```)", text, flags=re.S)             # never inside code blocks
    for i in range(0, len(parts), 2):
        parts[i] = _ASCII_BROKEN.sub(broken, _SPACED.sub(spaced, parts[i]))
    text = "".join(parts)
    if k:
        st["broken_words_joined"] = k
    return text, st


def clean_markdown(text: str) -> Tuple[str, Dict[str, int]]:
    """Complete cleanup without a model. Idempotent (a file with the MARKER is not touched)."""
    if is_cleaned(text[:600]):
        return text, {"already_cleaned": 1}
    stats: Counter = Counter()
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"^--- PAGE (\d+)( \(OCR\))? ---$", r"<!-- page \1 -->", text, flags=re.M)
    global _PDF_MODE
    text, n_wl = unbreak_word_lines(text)
    _PDF_MODE = n_wl > 0          # extra rules only for books with "one word per line"
    if _PDF_MODE:
        text = re.sub(r"(?m)^[ \t]*b[ \t]*\n?[ \t]*ullet[ \t]+", "• ", text)      # LaTeX \bullet extracted as 'b' + 'ullet'
    if n_wl:
        stats["joined_word_lines"] = n_wl
    for a, b in (("\u00ad", ""), ("\ufb01", "fi"), ("\ufb02", "fl"), ("\ufb00", "ff"), ("\ufb03", "ffi"),
                 ("\ufb04", "ffl"), ("\u00a0", " "), ("\u200b", ""), ("\ufeff", ""), ("\u2009", " "), ("\t", "    ")):
        text = text.replace(a, b)
    text, s_light = light_fixes(text)
    stats.update(s_light)
    text = re.sub(r"(?im)^\s*(this page (is )?intentionally left blank\.?|page \d+ of \d+)\s*$", "", text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)          # control characters from the PDF
    text, s1 = strip_headers(text)
    stats.update(s1)
    lines = text.split("\n")
    before = sum(1 for l in lines if l.strip().startswith("```"))
    lines, n_num = strip_listing_numbers(lines)
    stats["listing_numbers_removed"] = n_num
    lines = fence_code(lines)
    lines, s2 = strip_front_back(lines)
    stats.update(s2)
    stats["new_code_blocks"] = (sum(1 for l in lines if l.strip().startswith("```")) - before) // 2
    lines = fix_fence_langs(lines)
    lines, n_merged = merge_split_blocks(lines)
    stats["blocks_merged_across_pages"] = n_merged
    # lone numbers (pages) outside code
    in_f, kept = False, []
    for l in lines:
        if l.strip().startswith("```"):
            in_f = not in_f
        if not in_f and re.fullmatch(r"\s*\d{1,4}\s*", l):
            stats["page_numbers"] += 1
            continue
        kept.append(l)
    lines = kept
    n0 = len(lines)
    lines = add_headings(lines)
    lines = join_prose(lines)
    stats["joined_lines"] = n0 - len(lines)
    lines = tidy_blocks(lines)
    text = "\n".join(lines)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    # marker after the title
    if text.startswith("# "):
        first, _, rest = text.partition("\n")
        text = f"{first}\n{MARKER}\n{rest}"
    else:
        text = f"{MARKER}\n{text}"
    return text, dict(stats)


# ---------------------------------------------------------------------------
#  Broken code -> model (indentation only), strictly checked
# ---------------------------------------------------------------------------
def iter_fences(text: str):
    """Returns (start_line, end_line, language, code) for every properly paired ``` block."""
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        m = re.match(r"^\s*```\s*([\w+-]*)\s*$", lines[i])
        if m:
            j = i + 1
            while j < len(lines) and not re.match(r"^\s*```\s*$", lines[j]):
                j += 1
            if j >= len(lines):
                return
            yield i, j, m.group(1).lower(), "\n".join(lines[i + 1:j])
            i = j + 1
        else:
            i += 1


def _parses(code: str) -> Optional[str]:
    """None if OK, otherwise the kind of error."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            ast.parse(code)
            return None
        except IndentationError:
            return "indent"
        except SyntaxError as e:
            msg = str(e.msg or "")
            if "indent" in msg:
                return "indent"
            return "syntax"
        except Exception:
            return "other"


def parse_error(code: str) -> str:
    """The exact error Python reports (for the report)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            ast.parse(code)
            return ""
        except SyntaxError as e:
            ls = code.split("\n")
            line = ls[e.lineno - 1] if e.lineno and 0 < e.lineno <= len(ls) else ""
            return f"{type(e).__name__}: {e.msg} (line {e.lineno}: {line.strip()[:80]!r})"
        except Exception as e:
            return f"{type(e).__name__}: {e}"


def _parses_relaxed(code: str) -> bool:
    """Tolerant check: pseudo-code from a book (...do something..., def f(self, ...)), empty bodies."""
    if _parses(code) is None:
        return True
    c = re.sub(r"\.\.\.[^\n]*?\.\.\.", "...", code)          # ...do something...
    c = re.sub(r",\s*\.\.\.\s*\)", ")", c)                    # def f(self, ...)
    c = re.sub(r"\(\s*\.\.\.\s*\)", "()", c)
    c = textwrap.dedent(c)
    first = next((x.strip() for x in c.split("\n") if x.strip()), "")
    if re.match(r"(except\b|finally\s*:)", first):
        c = "try:\n    pass\n" + c                           # fragment: the try is in the text above
    elif re.match(r"(elif\b|else\s*:)", first):
        c = "if True:\n    pass\n" + c
    ls = c.split("\n")
    fixed = []
    for i, l in enumerate(ls):                                 # empty body after ':' -> pass
        fixed.append(l)
        if re.search(r":\s*(#.*)?$", l) and l.strip() and not l.lstrip().startswith("#"):
            nxt = next((x for x in ls[i + 1:] if x.strip()), None)
            ind = len(l) - len(l.lstrip())
            # empty body AT THE END of a fragment, or a syntax illustration "if cond:" / "else:" without a body
            if nxt is None or (len(nxt) - len(nxt.lstrip()) == ind and re.match(r"\s*(else|elif|except|finally)\b", nxt)):
                fixed.append(" " * (ind + 4) + "pass")
    return _parses("\n".join(fixed)) is None


def _repl_to_code(code: str) -> Optional[str]:
    """>>> / ... session that contains ONLY code (no printed results) -> plain code. Otherwise None."""
    out = []
    for l in code.split("\n"):
        m = re.match(r"^\s*(>>>|\.\.\.)\s?(.*)$", l)
        if m:
            if m.group(2).strip():
                out.append(m.group(2).rstrip())
            continue
        if not l.strip():
            out.append("")
            continue
        if _code_score(l) == 0 and not l.startswith((" ", "\t")):
            return None                                # looks like printed output
        out.append(l.rstrip())
    res = "\n".join(out).strip("\n")
    return res if res.strip() else None


def _apply_levels(code: str, levels: List[int]) -> Optional[str]:
    ls = code.split("\n")
    if len(levels) != len(ls) or any((not isinstance(x, int)) or x < 0 or x > 12 for x in levels):
        return None
    return "\n".join(("    " * lv + l.strip()) if l.strip() else "" for l, lv in zip(ls, levels))


def _needs_indent_fix(code: str) -> bool:
    if re.search(r"^\s*(>>>|\.\.\.) ", code, re.M):
        return False                      # REPL session – not touched
    err = _parses(code)
    if err is None or _parses_relaxed(code):
        return False                      # valid, or an intentionally indented fragment / pseudo-code from the book
    if err == "indent":
        return True
    # syntax error + a line ending with ':' followed by an unindented line = lost indentation
    ls = [l for l in code.split("\n") if l.strip()]
    for a, b in zip(ls, ls[1:]):
        if re.search(r":\s*(#.*)?$", a) and (len(b) - len(b.lstrip())) <= (len(a) - len(a.lstrip())):
            return True
    return False


_NONCODE = re.compile(r"^\s*(=+.*=+|-{3,}|[\w.-]+==[\d.]+[\w.]*|(source code|requirements|output|result|code)\s*:?|"
                      r"platform \w+ --.*|collected \d+ items?.*|rootdir:.*|\S+\.py [.FEsx]+.*|"
                      r"traceback \(most recent call last\):?|\$ .*|>>>\s*)\s*$", re.I)


def _deleted_noncode(code: str, ans: str) -> Optional[List[str]]:
    """If the answer = the original minus some WHOLE lines (program output, labels, pip freeze...),
    returns those removed lines; otherwise None. The remaining lines must be identical (except whitespace).
    Removed lines are not lost – they go into a text block below the code."""
    target = re.sub(r"\s+", "", ans)
    pos, deleted, total = 0, [], 0
    for line in code.split("\n"):
        ln = re.sub(r"\s+", "", line)
        if not ln:
            continue
        total += 1
        if target.startswith(ln, pos):
            pos += len(ln)
            continue
        deleted.append(line.strip())
    if pos != len(target) or not deleted or len(deleted) > max(1, 0.4 * total):
        return None
    return deleted


_TQ1 = "'" * 3
_TQ2 = '"' * 3
_ALLOWED_INS = {":", ")", "]", "}", "'", '"', "\\", ",", "pass", ":pass", "):", "]:", "))"}
_ALLOWED_REP = {(_TQ1, _TQ2), (_TQ2, _TQ1), ("'", '"'), ('"', "'"), ("–", "-"), ("—", "-"), ("//", "#")}


def _small_syntax_edits(code: str, ans: str) -> Optional[List[str]]:
    """Allowed small repairs of what OCR broke: an added character ( : ) ] quote pass ),
    swapped triple quotes, dash to minus, // to #. At most 3 edits, up to 8 characters in total."""
    import difflib
    x, y = re.sub(r"\s+", "", code), re.sub(r"\s+", "", ans)
    ops = [(t, x[i1:i2], y[j1:j2]) for t, i1, i2, j1, j2 in
           difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes() if t != "equal"]
    if not ops or len(ops) > 3 or sum(len(a) + len(b) for _, a, b in ops) > 8:
        return None
    desc = []
    for t, a, b in ops:
        if t == "insert" and b in _ALLOWED_INS:
            desc.append(f"added {b!r}")
        elif t == "replace" and (a, b) in _ALLOWED_REP:
            desc.append(f"{a!r}->{b!r}")
        else:
            return None
    return desc


def _same_tokens(a: str, b: str) -> bool:
    return re.sub(r"\s+", "", a) == re.sub(r"\s+", "", b)


_BLACK = None


def pep8(code: str) -> str:
    """PEP 8 via black (if installed); strings are not touched. If it cannot – returns the input unchanged."""
    global _BLACK
    if _BLACK is None:
        try:
            import black  # type: ignore
            _BLACK = black
        except Exception:
            _BLACK = False
    if not _BLACK or _parses(code) is not None:
        return code
    try:
        return _BLACK.format_str(code, mode=_BLACK.Mode(string_normalization=False, line_length=88)).rstrip("\n")
    except Exception:
        return code


SYSTEM_LEVELS = ("You are given Python code from a book whose indentation was lost. For EACH line, in order, "
                 "output its correct indentation level (0 = no indent, 1 = 4 spaces, 2 = 8 spaces, ...). "
                 "Lines inside open brackets continue at the level of the statement + 1. Empty lines get 0. "
                 "Return ONLY a JSON array of integers with exactly one number per line, nothing else.")

SYSTEM_FIX = ("You repair Python code extracted from a book (PDF/OCR). Restore the correct indentation "
              "(4 spaces per level) and format the code according to PEP 8 (spaces around operators and after "
              "commas, blank lines between functions/classes, line breaks). "
              "STRICT RULE: change ONLY whitespace and line breaks. Do NOT add, remove, rename, reorder or fix "
              "any other character – not even typos or missing parts. If the snippet is incomplete, keep it incomplete. "
              "Return ONLY the code, no explanations, no markdown fences.")


def fix_code_blocks(text: str, llm: Optional[Callable[[str, str], str]] = None, parallel: int = 6,
                    do_pep8: bool = True, progress: Optional[Callable[[str], None]] = None,
                    llm_pep8_fragments: bool = True, report: Optional[list] = None,
                    mark: bool = True) -> Tuple[str, Dict[str, int]]:
    """llm(system, user) -> str. Returns (new_text, statistics)."""
    stats: Counter = Counter()
    todo = {}
    blocks = [b for b in iter_fences(text) if b[2] in ("python", "py")]
    need_parse = set()
    repl_plain: Dict[int, str] = {}
    extras: Dict[int, List[str]] = {}
    notes: Dict[int, str] = {}
    for start, end, lang, code in blocks:
        stats["python_blocks"] += 1
        if not code.strip():
            continue
        if re.search(r"^\s*(>>>|\.\.\.)( |$)", code, re.M):
            plain = _repl_to_code(code)
            if plain is None:
                continue                               # a session with printed results stays as it is
            repl_plain[start] = plain
            code = plain
            if _parses(code) is None:
                continue                               # already valid code (just without >>>) – replaced below
        if _needs_indent_fix(code):
            todo[start] = code
            need_parse.add(start)
        elif _parses(code) is not None and llm_pep8_fragments:
            todo[start] = code                         # fragment black cannot handle -> PEP 8 via the model
    stats["broken"] = len(need_parse)
    stats["fragments_for_pep8"] = len(todo) - len(need_parse)
    fixed: Dict[int, str] = {}
    if progress and llm and todo:
        progress(f"Qwen: {len(todo)} code parts to repair…")
    if llm and todo:
        def check(start, code, ans):
            if ans is None:
                return None, "rejected_code_changed"
            if not _same_tokens(code, ans):
                dele = _deleted_noncode(code, ans)
                if dele is not None:
                    if not _parses_relaxed(ans):
                        return None, "rejected_does_not_parse"
                    extras[start] = dele                   # removed lines go into ```text below the code
                    return ans.rstrip(), "fixed_text_moved_out"
                edits = _small_syntax_edits(code, ans)
                if edits is not None:
                    if not _parses_relaxed(ans):
                        return None, "rejected_does_not_parse"
                    notes[start] = ", ".join(edits)        # small OCR repair – record what was added
                    return ans.rstrip(), "fixed_small_ocr_edits"
                return None, "rejected_code_changed"
            if start in need_parse and not _parses_relaxed(ans):
                return None, "rejected_does_not_parse"
            return ans.rstrip(), "fixed"

        details: Dict[int, dict] = {}

        def work(item):
            start, code = item
            # attempt 1: Qwen returns reformatted code (indentation + PEP 8)
            try:
                ans = llm(SYSTEM_FIX, code)
                ans = re.sub(r"^```(?:python|py)?\s*\n|\n?```\s*$", "", ans.strip())
            except Exception as e:
                ans = None
                details[start] = {"call_error": f"{type(e).__name__}: {e}"[:200]}
            new, st = check(start, code, ans)
            if new is not None:
                return start, new, st
            details.setdefault(start, {})["attempt1"] = (ans or "")[:1500]
            details[start]["reason1"] = st
            if start not in need_parse:
                return start, None, st
            # attempt 2: Qwen returns ONLY indentation levels (numbers) -> it cannot change a single character
            n = len(code.split("\n"))
            numbered = "\n".join(f"{i + 1}: {l.strip()}" for i, l in enumerate(code.split("\n")))
            try:
                raw = llm(SYSTEM_LEVELS, f"{n} lines:\n{numbered}")
                m = re.search(r"\[[\d,\s]*\]", raw)
                levels = [int(x) for x in re.findall(r"\d+", m.group(0))] if m else []
                ans2 = _apply_levels(code, levels)
            except Exception:
                ans2 = None
            new2, st2 = check(start, code, ans2)
            if new2 is not None:
                if do_pep8:
                    new2 = pep8(new2)
                return start, new2, "fixed_2nd_attempt"
            details[start]["attempt2_levels"] = (raw if 'raw' in locals() else "")[:400]
            details[start]["attempt2_code"] = (ans2 or "")[:1500]
            details[start]["reason2"] = st2
            return start, None, st2

        done = 0
        with ThreadPoolExecutor(max_workers=max(1, parallel)) as ex:
            for start, new, st in ex.map(work, todo.items()):
                stats[st] += 1
                done += 1
                if new is not None:
                    fixed[start] = new
                if progress:
                    progress(f"Qwen: code {done}/{len(todo)} (fixed {sum(v for k, v in stats.items() if k.startswith('fixed'))})")
    rejected: Dict[int, str] = {}
    if llm and todo:
        for start, code in todo.items():
            if start in fixed:
                continue
            reason = details.get(start, {}).get("reason2") or details.get(start, {}).get("reason1") or "unknown"
            kind = "broken" if start in need_parse else "fragment"
            rejected[start] = f"{kind}, {reason}"
            if report is not None:
                report.append({"line": start + 1, "kind": kind, "reason": reason, "error": parse_error(code),
                               "code": code[:3000], **details.get(start, {})})
    lines = text.split("\n")
    for start, end, lang, code in reversed(blocks):
        new = fixed.get(start, repl_plain.get(start, code))
        if start in repl_plain and start not in fixed and _parses(repl_plain[start]) is not None:
            new = code                                 # did not work -> the original >>> session stays
        if do_pep8:
            p = pep8(new)
            if p != new:
                stats["pep8"] += 1
                new = p
        if new != code:
            lines[start + 1:end] = new.split("\n")
        if start in extras and start in fixed:
            close = start + 1 + len(new.split("\n"))
            lines[close + 1:close + 1] = ["", "```text"] + extras[start] + ["```"]
        if mark and start in notes and start in fixed:
            lines.insert(start, f"<!-- code-fixed (OCR): {notes[start]} -->")
        if mark and start in rejected and "broken" in rejected[start]:
            lines.insert(start, f"<!-- code-not-fixed: {rejected[start]} -->")
    return "\n".join(lines), dict(stats)
