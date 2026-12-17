#!/usr/bin/env python3
"""
text_check.py – checks the quality of every converted book (Documents\\<domain>\\*.md) and shows WHAT is wrong,
with examples, so you see which books need attention. Read-only: it changes nothing.

  py text_check.py                 all domains  → Reports\\text_quality.md
  py text_check.py Forex           one domain
  py text_check.py --book "Documents\\archi\\SRE.md"     one book, all examples

Checks (outside code blocks):
  broken_hyphen   word broken at a line end and not joined: "per‐ sonal", "confer- ence"  (fixed by cleanup)
  typo_hyphen     typographic hyphen U+2010/U+2011 left in the text: "command‐line"   (fixed by cleanup)
  mojibake        text decoded with the wrong code page: "donâ€™t", "Ã©"               (fixed by cleanup)
  letter_spaced   "S U M M A R Y", "C h a p t e r"                                    (fixed by cleanup)
  dot_leaders     "Preface����" – dot leaders of a table of contents                    (fixed by cleanup)
  replacement     single U+FFFD "�" – the PDF had no character map, a letter is lost    (re-convert with OCR)
  private_use     Symbol-font / icon characters (U+E000–F8FF) that show as boxes        (cleanup maps Greek/math back)
  no_space        missing space after a sentence: "end.Next"                           (info, not scored)
  glued_words     very long "words" made of several words: "thequickbrownfox"           (info, not scored)
  repeated_line   a short line repeated many times – a running header/footer left over (report only)
  long_paragraph  a "paragraph" of more than 6,000 characters – paragraphs merged       (report only)
  garbage         tokens that are mostly symbols – bad OCR                             (report only)
The score is problems per 10,000 words; 0–2 good, 2–10 look at it, >10 bad.
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import contextlib
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent if APP_DIR.name.lower() == "app" else APP_DIR
DOCS = ROOT / "Documents"
REPORTS = ROOT / "Reports" if (ROOT / "Reports").exists() or not (ROOT / "_reports").exists() else ROOT / "_reports"

FENCE = re.compile(r"```.*?```", re.S)
INLINE_CODE = re.compile(r"`[^`\n]*`")
URL = re.compile(r"\bhttps?://\S+|\bwww\.\S+|\S+@\S+\.\w+")
WORD = re.compile(r"[A-Za-z]+")

MOJIBAKE = re.compile(r"â€[™œ\x9d“”˜¦¢\"]|â€|Ã[©¨¡¢£¤¥§ª«¬®¯°±²³´µ¶·¸¹º»¼½¾¿€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]|Â[ ·°±©®«»]")
LETTER_SPACED = re.compile(r"(?<![A-Za-z])(?:[A-Za-z] ){3,}[A-Za-z](?![A-Za-z])")
NO_SPACE = re.compile(r"\b[a-z]{3,}[.!?][A-Z][a-z]{2,}\b")
PRIVATE = re.compile("[-]")
TYPO_HY = re.compile(r"[A-Za-z][‐‑][A-Za-z]")
BROKEN_TYPO = re.compile(r"\b([A-Za-z]+)[‐‑] +([a-z]+)\b")
BROKEN_ASCII = re.compile(r"\b([A-Za-z]{2,})- ([a-z]{2,})\b")
GARBAGE = re.compile(r"(?<!\S)[^\w\s]{4,}(?!\S)")          # a "word" made only of symbols (letters of any script are fine)

CHECKS = ["broken_hyphen", "typo_hyphen", "mojibake", "letter_spaced", "dot_leaders", "replacement", "private_use",
          "repeated_line", "long_paragraph", "garbage", "no_space", "glued_words"]
FIXED_BY_CLEANUP = {"broken_hyphen", "typo_hyphen", "mojibake", "letter_spaced", "dot_leaders", "private_use"}
INFO_ONLY = {"no_space", "glued_words"}            # many false alarms (code names in the text) – shown, not scored


def prose(text: str) -> str:
    """Text without code blocks, inline code, URLs, HTML comments and image links."""
    t = FENCE.sub("\n", text)
    t = re.sub(r"<!--.*?-->", " ", t, flags=re.S)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = INLINE_CODE.sub(" ", t)
    return URL.sub(" ", t)


def check_text(text: str, n_examples: int = 4) -> dict:
    """{'words': n, 'counts': Counter, 'examples': {check: [..]}, 'score': float}"""
    p = prose(text)
    words = WORD.findall(p)
    vocab = Counter(w.lower() for w in words)
    cnt: Counter = Counter()
    ex: dict = defaultdict(list)

    def hit(kind, sample, n=1):
        cnt[kind] += n
        if len(ex[kind]) < n_examples and sample not in ex[kind]:
            ex[kind].append(sample)

    for m in BROKEN_TYPO.finditer(p):
        hit("broken_hyphen", m.group(0))
    for m in BROKEN_ASCII.finditer(p):
        a, b = m.group(1), m.group(2)
        if b.lower() not in ("and", "or", "to", "the", "of", "in", "as", "vs") and vocab.get((a + b).lower(), 0) >= 1:
            hit("broken_hyphen", m.group(0))           # "confer- ence" when "conference" occurs in the book
    for m in TYPO_HY.finditer(p):
        hit("typo_hyphen", p[max(0, m.start() - 8):m.end() + 8].strip())
    for m in MOJIBAKE.finditer(p):
        hit("mojibake", p[max(0, m.start() - 10):m.end() + 10].replace("\n", " "))
    for m in LETTER_SPACED.finditer(p):
        w = m.group(0).replace(" ", "")
        if vocab.get(w.lower(), 0) >= (1 if w.isupper() else 2):     # a real word, not formula variables "a b c d"
            hit("letter_spaced", m.group(0))
    for m in re.finditer("\ufffd{3,}", p):
        hit("dot_leaders", p[max(0, m.start() - 20):m.start()].replace("\n", " ") + "\ufffd\ufffd\ufffd")
    for m in re.finditer("(?<!\ufffd)\ufffd{1,2}(?!\ufffd)", p):
        hit("replacement", p[max(0, m.start() - 20):m.end() + 20].replace("\n", " "))
    for m in PRIVATE.finditer(p):
        hit("private_use", f"U+{ord(m.group(0)):04X} …{p[max(0, m.start() - 15):m.end() + 15]}…".replace("\n", " "))
    for m in NO_SPACE.finditer(p):
        hit("no_space", m.group(0))
    for w, n in vocab.items():
        if len(w) >= 22 and n <= 2 and not re.search(r"(.)\1\1", w):
            hit("glued_words", w, n)
    lines = Counter(ln.strip() for ln in p.splitlines() if 3 <= len(ln.strip()) <= 60
                    and not ln.lstrip().startswith(("#", "|", "-", "*", "!", ">", "•")))
    for ln, n in lines.items():
        if n >= 20 and WORD.search(ln) and not re.search(r"[=;{}()\[\]<>]|^\w+:", ln):
            hit("repeated_line", f"{ln} (×{n})")
    for para in re.split(r"\n\s*\n", p):
        if len(para) > 6000 and not para.lstrip().startswith("|"):            # tables are long on purpose
            hit("long_paragraph", para[:90].replace("\n", " ") + " …")
    for m in GARBAGE.finditer(p):
        tok = m.group(0)
        if not re.fullmatch(r"(.)\1+|[-=_*#~.·•…—–|+<>/\\:;!?,()\[\]{}'\"`^%$&@→←↑↓]+", tok):   # rules, arrows, ascii art
            hit("garbage", tok)
    n = max(len(words), 1)
    weight = {"repeated_line": 3, "long_paragraph": 20}
    score = sum(v * weight.get(k, 1) for k, v in cnt.items() if k not in INFO_ONLY) / n * 10000
    return {"words": len(words), "counts": cnt, "examples": dict(ex), "score": round(score, 1)}


def books(domain: str = "") -> list:
    base = DOCS / domain if domain else DOCS
    return sorted(p for p in base.rglob("*.md") if not any(x.startswith("_") for x in p.relative_to(DOCS).parts))


def grade(score: float) -> str:
    return "🟢" if score <= 2 else "🟡" if score <= 10 else "🔴"


def report(domain: str = "") -> str:
    rows, totals, books_with = [], Counter(), Counter()
    files = books(domain)
    for i, f in enumerate(files, 1):
        with contextlib.suppress(Exception):
            r = check_text(f.read_text(encoding="utf-8", errors="replace"))
            rows.append((f, r))
            totals.update(r["counts"])
            books_with.update(k for k, v in r["counts"].items() if v)
        if i % 50 == 0:
            print(f"   [{i}/{len(files)}] checked", flush=True)
    rows.sort(key=lambda x: -x[1]["score"])
    good = sum(1 for _, r in rows if r["score"] <= 2)
    mid = sum(1 for _, r in rows if 2 < r["score"] <= 10)
    bad = sum(1 for _, r in rows if r["score"] > 10)
    L = ["# Text quality of the converted books", "",
         f"{len(rows)} books{' in ' + domain if domain else ''} · 🟢 good {good} · 🟡 look at it {mid} · 🔴 bad {bad}", "",
         "Score = problems per 10,000 words (left-over headers count ×3, merged paragraphs ×20). "
         "✔ = the next **Clean up existing Markdown** fixes it automatically. *info* = shown, not scored (often code names).", "",
         "## Problems in all books", "", "| Problem | Found | Books | Fixed by cleanup |", "|---|---|---|---|"]
    for k in CHECKS:
        if totals[k]:
            L.append(f"| {k} | {totals[k]:,} | {books_with[k]} | "
                     f"{'✔' if k in FIXED_BY_CLEANUP else 'info' if k in INFO_ONLY else '– report only'} |")
    L += ["", "## Worst books (examples)", ""]
    for f, r in rows[:60]:
        if r["score"] <= 2:
            break
        L.append(f"### {grade(r['score'])} {f.relative_to(DOCS)} – score {r['score']}")
        for k in CHECKS:
            if r["counts"].get(k):
                L.append(f"- **{k}** ×{r['counts'][k]}: " + " · ".join(f"`{e}`" for e in r["examples"].get(k, [])))
        L.append("")
    L += ["## All books", "", "| | Book | Score | Words | Main problem |", "|---|---|---|---|---|"]
    for f, r in rows:
        main = max(r["counts"].items(), key=lambda kv: kv[1])[0] if r["counts"] else ""
        L.append(f"| {grade(r['score'])} | {f.relative_to(DOCS)} | {r['score']} | {r['words']:,} | {main} |")
    return "\n".join(L)


def main() -> None:
    for s in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            s.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:]
    if "--help" in args or "-h" in args:
        return print(__doc__)
    if "--book" in args:
        f = Path(args[args.index("--book") + 1])
        r = check_text(f.read_text(encoding="utf-8", errors="replace"), n_examples=30)
        print(f"{grade(r['score'])} {f.name}: score {r['score']} · {r['words']:,} words")
        for k in CHECKS:
            if r["counts"].get(k):
                print(f"  {k} ×{r['counts'][k]}: " + " · ".join(r["examples"].get(k, [])))
        return
    domain = next((a for a in args if not a.startswith("-")), "")
    print(f"🔎 checking the text of {'all books' if not domain else domain} …", flush=True)
    txt = report(domain)
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / "text_quality.md"
    out.write_text(txt, encoding="utf-8")
    head = txt.split("## Worst books")[0]
    print(head)
    print(f"📄 {out}")


if __name__ == "__main__":
    main()
