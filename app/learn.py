#!/usr/bin/env python3
"""
learn.py – turns the encyclopedia of a domain into (1) one export file and (2) Anki flash cards.

  python learn.py --export Python               -> Documents\\_Knowledge\\Python\\_export\\
                                                     Python_knowledge.json, Python_knowledge.db (SQLite),
                                                     Python_all.md (all pages in one file), images\\
  python learn.py --cards Python [--topic asyncio] [--force]
                                                  -> Qwen writes cards for every page (cached in _cards\\;
                                                     only changed pages are redone)
  python learn.py --anki Python                 -> _export\\Python_cards.apkg  (double-click = import into Anki)
  python learn.py --all Python                  -> export + cards + anki in one go
  python learn.py --status Python               -> how many pages have cards

Card types:  basic (question → answer) · cloze (fill in the blank) · code ("what does this print?" –
the answer is the REAL output of running the example, not a guess).
Re-importing the .apkg updates existing cards (stable IDs) – your Anki review history is kept.
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import knowledge_mcp_server as K  # noqa: E402  (paths, Qwen client, code safety rules)

CARDS_PER_PAGE = int(os.environ.get("LEARN_CARDS_PER_PAGE", "12"))
CODE_IMAGES = os.environ.get("LEARN_CODE_IMAGES", "1") != "0"          # code on cards as a picture (always formatted right)
IMAGE_FORMAT = os.environ.get("LEARN_IMAGE_FORMAT", "png").lower()      # png = sharp text; jpg = also possible
CODE_STYLE = os.environ.get("LEARN_CODE_STYLE", "one-dark")             # any Pygments style
CODE_FONT_PX = int(os.environ.get("LEARN_CODE_FONT_PX", "20"))          # size on the card (drawn 2x for sharp phones)
CODE_WRAP = int(os.environ.get("LEARN_CODE_WRAP", "88"))                # longer lines wrap with »
CARD_LANGUAGE = os.environ.get("LEARN_LANGUAGE", K.LANGUAGE)


def say(*a):
    print(*a, flush=True)


# ===================================================================
#  reading the pages
# ===================================================================

_FRONT_RE = re.compile(r"^---\n(.*?)\n---\n", re.S)
_SEC_RE = re.compile(r"^## (.+)$", re.M)
_CODE_RE = re.compile(r"```(\w*)[^\n]*\n(.*?)```(?:\n<!-- (?:code|kod): ([^>]*)-->)?", re.S)
_IMG_RE = re.compile(r"!\[([^\]]*)\]\(<?([^)>]+?)>?\)")


def _pages(domain: str) -> List[Path]:
    d = K._domain_dir(domain)
    return sorted(p for p in d.glob("[0-9][0-9][0-9]_*.md") if not p.name.startswith("000_"))


def parse_page(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    front: Dict[str, str] = {}
    m = _FRONT_RE.match(text)
    body = text
    if m:
        for ln in m.group(1).splitlines():
            if ":" in ln:
                k, v = ln.split(":", 1)
                front[k.strip()] = v.strip()
        body = text[m.end():]
    title = re.search(r"^# (.+)$", body, re.M)
    sections: List[Tuple[str, str]] = []
    parts = _SEC_RE.split(body)
    for i in range(1, len(parts), 2):
        sections.append((parts[i].strip(), parts[i + 1].strip()))
    code = [{"lang": c.group(1) or "text", "code": c.group(2).rstrip(), "check": (c.group(3) or "").strip()}
            for c in _CODE_RE.finditer(body)]
    figures = []
    for cap, rel in _IMG_RE.findall(body):
        p = (path.parent / rel).resolve()
        figures.append({"caption": cap, "rel": rel, "path": str(p), "exists": p.exists()})
    sources = []
    for name, txt in sections:
        if name.lower() in ("sources", "izvori"):
            sources = [re.sub(r"\*\*|\[|\]", "", ln.lstrip("- ")).strip() for ln in txt.splitlines() if ln.strip()]
    return {"id": front.get("id") or re.sub(r"^\d+_", "", path.stem), "file": path.name,
            "order": int(path.stem.split("_")[0]), "topic": front.get("topic") or (title.group(1) if title else path.stem),
            "front": front, "sections": sections, "code": code, "figures": figures, "sources": sources,
            "text": text, "hash": hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]}


def _section_of(domain: str) -> Dict[str, str]:
    """topic id -> section name from the topic map."""
    out = {}
    try:
        for sec in K.load_map(domain).get("sections", []):
            for t in sec.get("topics", []):
                out[t["id"]] = sec.get("name", "")
    except Exception:
        pass
    return out


# ===================================================================
#  1) EXPORT
# ===================================================================

def export(domain: str) -> str:
    pages = [parse_page(p) for p in _pages(domain)]
    if not pages:
        return f"❌ No encyclopedia pages for '{domain}' yet."
    secs = _section_of(domain)
    out = K._domain_dir(domain) / "_export"
    img_dir = out / "images"
    out.mkdir(parents=True, exist_ok=True)
    img_dir.mkdir(exist_ok=True)
    n_img = 0
    for pg in pages:
        for f in pg["figures"]:
            if f["exists"]:
                src = Path(f["path"])
                dst = img_dir / f"{pg['id']}__{src.parent.name}__{src.name}"
                if not dst.exists():
                    shutil.copy2(src, dst)
                    n_img += 1
                f["export_name"] = f"images/{dst.name}"
    data = {"domain": domain, "exported": datetime.now().isoformat(timespec="seconds"),
            "topics": [{"id": p["id"], "order": p["order"], "topic": p["topic"], "section": secs.get(p["id"], ""),
                        "date": p["front"].get("date", ""), "source_books": p["front"].get("source_books", ""),
                        "code_check": p["front"].get("code_check", ""),
                        "sections": [{"heading": h, "text": t} for h, t in p["sections"]],
                        "code": p["code"], "figures": p["figures"], "sources": p["sources"]} for p in pages]}
    jf = out / f"{domain}_knowledge.json"
    jf.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    dbf = out / f"{domain}_knowledge.db"
    if dbf.exists():
        dbf.unlink()
    con = sqlite3.connect(dbf)
    con.executescript("""
        CREATE TABLE topics(id TEXT PRIMARY KEY, ord INTEGER, topic TEXT, section TEXT, date TEXT, source_books TEXT,
                            code_check TEXT, markdown TEXT);
        CREATE TABLE sections(topic_id TEXT, n INTEGER, heading TEXT, text TEXT);
        CREATE TABLE code_examples(topic_id TEXT, n INTEGER, lang TEXT, code TEXT, check_result TEXT);
        CREATE TABLE figures(topic_id TEXT, caption TEXT, file TEXT);
        CREATE TABLE sources(topic_id TEXT, source TEXT);
        CREATE VIRTUAL TABLE search USING fts5(topic_id, topic, text);
    """)
    for p in pages:
        con.execute("INSERT INTO topics VALUES(?,?,?,?,?,?,?,?)", (p["id"], p["order"], p["topic"], secs.get(p["id"], ""),
                    p["front"].get("date", ""), p["front"].get("source_books", ""), p["front"].get("code_check", ""), p["text"]))
        con.executemany("INSERT INTO sections VALUES(?,?,?,?)", [(p["id"], i, h, t) for i, (h, t) in enumerate(p["sections"])])
        con.executemany("INSERT INTO code_examples VALUES(?,?,?,?,?)",
                        [(p["id"], i, c["lang"], c["code"], c["check"]) for i, c in enumerate(p["code"])])
        con.executemany("INSERT INTO figures VALUES(?,?,?)", [(p["id"], f["caption"], f.get("export_name", "")) for f in p["figures"]])
        con.executemany("INSERT INTO sources VALUES(?,?)", [(p["id"], s) for s in p["sources"]])
        con.execute("INSERT INTO search VALUES(?,?,?)", (p["id"], p["topic"], p["text"]))
    con.commit()
    con.close()

    md = [f"# {domain} – knowledge base\n\n_Exported {datetime.now():%Y-%m-%d} · {len(pages)} topics_\n"]
    cur = None
    for p in pages:
        s = secs.get(p["id"], "")
        if s and s != cur:
            md.append(f"\n# {s}\n")
            cur = s
        body = _FRONT_RE.sub("", p["text"]).replace("\n# ", "\n## ", 1) if p["text"].startswith("---") else p["text"]
        body = re.sub(r"^(#{1,5}) ", lambda m: "#" + m.group(1) + " ", body, flags=re.M)   # one level deeper
        for f in p["figures"]:
            if f.get("export_name"):
                body = body.replace(f"({f['rel']})", f"({f['export_name']})").replace(f"(<{f['rel']}>)", f"(<{f['export_name']}>)")
        md.append(body.strip() + "\n")
    (out / f"{domain}_all.md").write_text("\n".join(md), encoding="utf-8")
    return (f"📦 Export of '{domain}': {len(pages)} topics, {sum(len(p['code']) for p in pages)} code examples, "
            f"{sum(len(p['figures']) for p in pages)} figures ({n_img} new copied)\n"
            f"   {jf.name} · {dbf.name} (SQLite, full-text table 'search') · {domain}_all.md · images\\\n   📂 {out}")


# ===================================================================
#  2) CARDS (Qwen)
# ===================================================================

SYSTEM_CARDS = f"""You make Anki flash cards from ONE encyclopedia page, for long-term learning and practical use.
Rules:
- Use ONLY facts from the page. Do not invent anything.
- One fact per card (atomic). Short, precise questions; short answers (max ~40 words).
- Mix types: "basic" (front = question, back = answer) and "cloze" (text with {{{{c1::hidden part}}}}; one or two clozes).
- Prefer what is useful in practice: what something does, when to use it, how to call it, common mistakes, differences.
- Teach the CURRENT way. From "Outdated approaches" make at most 1–2 cards of the form "What replaces X?".
- No cards about the sources, book names, page structure or "this page".
- Commands and code go in a fenced block with the language (```bash, ```python, ```sql …, max 8 lines) – it is shown
  as a nicely formatted picture. Use inline `code` only for single names (a function, an option).
  Typical "how do I" card: front = "How do you show details of a directory itself, not its contents?",
  back = "```bash\nls -ld <folder>\n```\n`-d` = the directory itself, `-l` = long format".
  Use <placeholders> for things the user fills in.
- Language: {CARD_LANGUAGE}. Technical terms and code stay as they are.
Answer ONLY with JSON: {{"cards": [{{"type": "basic", "front": "...", "back": "..."}}, {{"type": "cloze", "text": "..."}}]}}"""


def _cards_dir(domain: str) -> Path:
    return K._domain_dir(domain) / "_cards"


def _run_output(code: str) -> Optional[str]:
    """Real stdout of a page example that already passed the code check (same safety rules as the code check)."""
    if K._RIZIK.search(code) or K._missing_modules(code) or re.search(r"^\s*>>> ", code, re.M):
        return None
    with tempfile.TemporaryDirectory(prefix="learn_code_") as td:
        f = Path(td) / "example.py"
        f.write_text(code, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG")}
        env.update(PYTHONIOENCODING="utf-8", MPLBACKEND="Agg", PYTHONHASHSEED="0")
        try:
            r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(f)], cwd=td, env=env, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=K.CODE_TIMEOUT)
        except subprocess.TimeoutExpired:
            return None
    out = r.stdout.strip()
    if r.returncode != 0 or not out or len(out.splitlines()) > 12 or len(out) > 600:
        return None
    if re.search(r"0x[0-9a-f]{6,}|\d{4}-\d\d-\d\d[ T]\d\d:\d\d|\d+\.\d{5,}", out):
        return None                                        # addresses, timestamps, timings change every run
    return out


def _code_cards(pg: dict) -> List[dict]:
    cards = []
    for c in pg["code"]:
        if c["lang"] != "python" or not c["check"].startswith("ok") or len(c["code"].splitlines()) > 25:
            continue
        out = _run_output(c["code"])
        if out is not None:
            cards.append({"type": "code", "front": c["code"], "back": out})
        if len(cards) >= 3:
            break
    return cards


def make_cards(domain: str, topic: str = "", force: bool = False) -> str:
    pages = _pages(domain)
    if topic:
        t = K.find_topic(domain, topic)
        pages = [p for p in pages if t and p.stem.endswith("_" + t["id"])]
        if not pages:
            return f"❌ Topic '{topic}' has no page in '{domain}'."
    cd = _cards_dir(domain)
    cd.mkdir(parents=True, exist_ok=True)
    made = skipped = failed = n_cards = 0
    for i, path in enumerate(pages, 1):
        pg = parse_page(path)
        cf = cd / f"{pg['id']}.json"
        if cf.exists() and not force:
            with_old = json.loads(cf.read_text(encoding="utf-8"))
            if with_old.get("page_hash") == pg["hash"]:
                skipped += 1
                continue
        say(f"[{i}/{len(pages)}] {pg['topic']} – Qwen is writing cards")
        body = "\n\n".join(f"## {h}\n{t}" for h, t in pg["sections"] if h.lower() not in ("sources", "izvori", "see also", "vidi i"))
        body = re.sub(r"\[K\d+(?:,\s*K\d+)*\]", "", body)
        body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
        try:
            data = K.llm_json(SYSTEM_CARDS, f"TOPIC: {pg['topic']}\nNUMBER OF CARDS: about {CARDS_PER_PAGE}\n\nPAGE:\n{body[:24000]}",
                              max_tokens=4000)
        except Exception as e:
            failed += 1
            say(f"   ❌ {type(e).__name__}: {e}")
            continue
        cards = []
        for c in (data.get("cards", []) if isinstance(data, dict) else []):
            if c.get("type") == "cloze" and "{{c" in (c.get("text") or ""):
                cards.append({"type": "cloze", "text": c["text"].strip()})
            elif c.get("front") and c.get("back"):
                cards.append({"type": "basic", "front": c["front"].strip(), "back": c["back"].strip()})
        cards += _code_cards(pg)
        cf.write_text(json.dumps({"topic": pg["topic"], "id": pg["id"], "page_hash": pg["hash"],
                                  "date": datetime.now().isoformat(timespec="seconds"), "cards": cards},
                                 ensure_ascii=False, indent=1), encoding="utf-8")
        made += 1
        n_cards += len(cards)
        say(f"   ✅ {len(cards)} cards")
    return (f"\n🃏 Cards for '{domain}': {made} pages done ({n_cards} cards), {skipped} unchanged (kept), {failed} failed"
            + ("\n   Failed pages: run again (LLM server reachable?) – done pages are kept." if failed else ""))


# ===================================================================
#  code -> picture (for Anki: formatting, indentation and colours are always right)
# ===================================================================

_FONT_FILES = [os.environ.get("LEARN_CODE_FONT", ""),
               r"C:\Windows\Fonts\consola.ttf", r"C:\Windows\Fonts\CascadiaMono.ttf", r"C:\Windows\Fonts\lucon.ttf",
               r"C:\Windows\Fonts\cour.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
               "/System/Library/Fonts/Menlo.ttc", "/Library/Fonts/Menlo.ttc"]
_BOLD = {"consola.ttf": "consolab.ttf", "DejaVuSansMono.ttf": "DejaVuSansMono-Bold.ttf", "cour.ttf": "courbd.ttf"}
_LEXER_ALIAS = {"sh": "bash", "shell": "bash", "zsh": "bash", "terminal": "console", "ps": "powershell", "ps1": "powershell",
                "py": "python", "python3": "python", "js": "javascript", "yml": "yaml", "dockerfile": "docker", "": "text"}
_fonts: Dict[Tuple[int, bool], object] = {}


def _font(px: int, bold: bool = False):
    from PIL import ImageFont
    key = (px, bold)
    if key not in _fonts:
        f = None
        for path in _FONT_FILES:
            if not path or not Path(path).exists():
                continue
            if bold and Path(path).name in _BOLD and (Path(path).parent / _BOLD[Path(path).name]).exists():
                path = str(Path(path).parent / _BOLD[Path(path).name])
            try:
                f = ImageFont.truetype(path, px)
                break
            except Exception:
                continue
        _fonts[key] = f or ImageFont.load_default(px)
    return _fonts[key]


def _wrap(lines: List[str], width: int) -> List[Tuple[str, bool]]:
    """(text, is_continuation) – long lines are wrapped, the rest of the line keeps the indentation."""
    out = []
    for ln in lines:
        ln = ln.replace("\t", "    ")
        if len(ln) <= width:
            out.append((ln, False))
            continue
        ind = len(ln) - len(ln.lstrip())
        first = True
        while ln:
            cut = width if first else width - ind - 2
            if len(ln) <= cut:
                out.append((ln if first else " " * ind + ln, not first))
                break
            sp = ln.rfind(" ", int(cut * 0.6), cut)
            sp = sp if sp > 0 else cut
            out.append((ln[:sp] if first else " " * ind + ln[:sp], not first))
            ln = ln[sp:].lstrip() if sp != cut else ln[sp:]
            first = False
    return out


def render_code(code: str, lang: str, media_dir: Path, kind: str = "code") -> Tuple[str, int, int]:
    """Draws code (or program output) as a terminal-style picture with syntax colours.
    Returns (file name, width, height) – width/height are the size shown on the card."""
    from PIL import Image, ImageDraw
    from pygments.lexers import get_lexer_by_name, TextLexer
    from pygments.styles import get_style_by_name
    from pygments.token import Token
    code = code.strip("\n").rstrip()
    lang = (lang or "").lower()
    lang = _LEXER_ALIAS.get(lang, lang)
    key = hashlib.sha1(f"{kind}|{lang}|{CODE_STYLE}|{CODE_FONT_PX}|{CODE_WRAP}|v2|{code}".encode("utf-8")).hexdigest()[:16]
    ext = "jpg" if IMAGE_FORMAT in ("jpg", "jpeg") else "png"
    name = f"code_{key}.{ext}"
    path = media_dir / name
    try:
        style = get_style_by_name(CODE_STYLE)
    except Exception:
        style = get_style_by_name("monokai")
    bg = style.background_color or "#272822"
    default_fg = "#" + (style.style_for_token(Token.Text).get("color") or "abb2bf")
    if kind == "output":
        lexer = TextLexer()
        title = "output"
    else:
        try:
            lexer = get_lexer_by_name(lang) if lang not in ("text", "") else TextLexer()
        except Exception:
            lexer = TextLexer()
        title = lang or "text"
    # a short shell command gets a $ prompt (like in a terminal)
    lines = code.splitlines() or [""]
    prompt = kind == "code" and lang == "bash" and len(lines) <= 4 and not code.startswith("#!") and \
        not any(l.strip().startswith(("$", "#", "if ", "for ", "while ", "function ", "}")) for l in lines)
    S = 2                                                   # drawn twice as big -> sharp on phones / retina
    fpx = CODE_FONT_PX * S
    font, bold = _font(fpx), _font(fpx, True)
    cw = max(1, int(round(font.getlength("M"))))
    lh = int(fpx * 1.45)
    pad, bar = 18 * S, 30 * S
    # colour every character
    colored: List[List[Tuple[str, str, bool]]] = [[]]
    for ttype, val in lexer.get_tokens(code):
        st = style.style_for_token(ttype)
        col = "#" + st["color"] if st.get("color") else default_fg
        if kind == "output":
            col = "#d7dae0"
        for i, part in enumerate(val.split("\n")):
            if i:
                colored.append([])
            if part:
                colored[-1].append((part, col, bool(st.get("bold"))))
    while colored and not colored[-1]:
        colored.pop()
    plain = ["".join(t for t, _, _ in ln) for ln in colored] or [""]
    wrapped = _wrap(plain, CODE_WRAP)
    pw = 2 if prompt else 0
    width = max(len(t) for t, _ in wrapped) + pw + (2 if any(c for _, c in wrapped) else 0)
    W = max(pad * 2 + cw * max(width, 18), 260 * S)
    H = bar + pad + lh * len(wrapped) + pad - int(fpx * 0.3)
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=10 * S, fill=bg)
    head = "#21252b" if kind != "output" else "#1b1d23"
    d.rounded_rectangle([0, 0, W - 1, bar + 10 * S], radius=10 * S, fill=head)
    d.rectangle([0, bar, W - 1, bar + 10 * S], fill=bg)
    for i, c in enumerate(("#ff5f56", "#ffbd2e", "#27c93f")):
        cx, cy = pad + i * 20 * S, bar // 2
        d.ellipse([cx - 6 * S, cy - 6 * S, cx + 6 * S, cy + 6 * S], fill=c)
    tf = _font(13 * S)
    d.text((W - pad - tf.getlength(title), bar // 2), title, font=tf, fill="#7f848e", anchor="lm")
    # draw characters line by line, following the wrapping
    flat = [[(ch, col, b) for t, col, b in ln for ch in t] for ln in colored] or [[]]
    y = bar + pad
    li, pos = 0, 0
    for text, cont in wrapped:
        x = pad
        if prompt:
            d.text((x, y), "$" if not cont else " ", font=font, fill="#98c379")
            x += cw * 2
        if cont:
            d.text((x, y), "»", font=font, fill="#5c6370")
            x += cw * 2
            ind = len(text) - len(text.lstrip())
            x += cw * ind - cw * 2 if ind >= 2 else 0
            text = text.lstrip()
        src = flat[li] if li < len(flat) else []
        n = len(text)
        for ch, col, b in src[pos:pos + n]:
            if ch != " ":
                d.text((x, y), ch, font=bold if b else font, fill=col)
            x += cw
        pos += n
        if pos >= len(src):
            li, pos = li + 1, 0
        else:
            while pos < len(src) and src[pos][0] == " ":    # the space where the line was cut
                pos += 1
        y += lh
    media_dir.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        if ext == "jpg":
            img.save(path, "JPEG", quality=92, optimize=True)
        else:
            img.save(path, "PNG")
    return name, W // S, H // S


# ===================================================================
#  3) ANKI package (.apkg)
# ===================================================================

def _stable_id(*parts: str) -> int:
    return int(hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:9], 16) + (1 << 30)


_MEDIA: Dict[str, Path] = {}                                # file name -> path, collected for the .apkg
_MEDIA_DIR: List[Path] = []


def _code_html(code: str, lang: str, kind: str = "code") -> str:
    """A code block on a card: a picture (always formatted right) + the code as hidden text (so Anki search finds it)."""
    if CODE_IMAGES and _MEDIA_DIR:
        try:
            name, w, h = render_code(code, lang, _MEDIA_DIR[0], kind)
            _MEDIA[name] = _MEDIA_DIR[0] / name
            return (f'<div class="codeimg"><img src="{name}" width="{w}" style="max-width:100%;height:auto"></div>'
                    f'<span class="codetext">{html.escape(code)}</span>')
        except Exception as e:                                 # no Pillow/Pygments/font -> text as before
            say(f"   ⚠ code picture failed ({type(e).__name__}: {e}) – using text")
    return f"<pre><code>{html.escape(code.strip())}</code></pre>"


def _md_html(text: str) -> str:
    """Small Markdown -> HTML for cards (code blocks as pictures, inline code, bold, italics, lists, line breaks)."""
    blocks: List[str] = []

    def keep(m):
        blocks.append(_code_html(m.group(2).strip("\n"), m.group(1)))
        return f"\x00{len(blocks) - 1}\x00"
    t = re.sub(r"```(\w*)\n?(.*?)```", keep, text, flags=re.S)
    t = html.escape(t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![*\w])\*([^*\n]+)\*(?!\w)", r"<i>\1</i>", t)
    t = re.sub(r"^\s*[-*] ", "• ", t, flags=re.M)
    t = t.replace("\n", "<br>")
    return re.sub(r"\x00(\d+)\x00", lambda m: blocks[int(m.group(1))], t)


def _cloze_html(text: str) -> str:
    """Like _md_html but keeps {{c1::...}} intact."""
    parts = re.split(r"(\{\{c\d+::.*?\}\})", text)
    out = []
    for p in parts:
        m = re.match(r"\{\{(c\d+)::(.*?)(::.*?)?\}\}$", p)
        out.append(f"{{{{{m.group(1)}::{_md_html(m.group(2))}{m.group(3) or ''}}}}}" if m else _md_html(p))
    return "".join(out)


_CSS = """.card{font-family:Segoe UI,Arial,sans-serif;font-size:19px;text-align:left;color:#1f2937;background:#fff;line-height:1.45}
pre{background:#f3f4f6;padding:10px;border-radius:6px;font-size:15px;overflow-x:auto;text-align:left}
code{font-family:Consolas,Menlo,monospace;background:#f3f4f6;padding:1px 4px;border-radius:4px}
pre code{background:none;padding:0}.codeimg{margin:8px 0}.codeimg img{border-radius:8px}
.codetext{display:none}.topic{font-size:13px;color:#6b7280;margin-bottom:8px}.cloze{font-weight:bold;color:#2563eb}
.nightMode .card,.night_mode .card{color:#e5e7eb;background:#1f2937}.nightMode pre,.nightMode code{background:#111827}"""


def build_anki(domain: str, cards_dir: Optional[Path] = None, out_dir: Optional[Path] = None,
               deck_root: str = "Knowledge", secs: Optional[Dict[str, str]] = None, apkg_name: str = "") -> str:
    """Anki package from card files (<id>.json with "cards"). Also used by destileria.py with its own folders."""
    try:
        import genanki
    except ImportError:
        return "❌ genanki is not installed: py -m pip install genanki"
    cd = cards_dir or _cards_dir(domain)
    files = sorted(cd.glob("*.json")) if cd.exists() else []
    if not files:
        return f"❌ No cards for '{domain}' yet – first: python learn.py --cards {domain}"
    secs = _section_of(domain) if secs is None else secs
    basic = genanki.Model(_stable_id("model", "basic"), "Knowledge – basic",
                          fields=[{"name": "Front"}, {"name": "Back"}, {"name": "Topic"}],
                          templates=[{"name": "Card", "qfmt": "<div class=topic>{{Topic}}</div>{{Front}}",
                                      "afmt": "{{FrontSide}}<hr id=answer>{{Back}}"}], css=_CSS)
    code = genanki.Model(_stable_id("model", "code"), "Knowledge – code output",
                         fields=[{"name": "Code"}, {"name": "Output"}, {"name": "Topic"}],
                         templates=[{"name": "Card", "qfmt": "<div class=topic>{{Topic}} · what does this print?</div>{{Code}}",
                                     "afmt": "{{FrontSide}}<hr id=answer>{{Output}}"}], css=_CSS)
    cloze = genanki.Model(_stable_id("model", "cloze"), "Knowledge – cloze",
                          fields=[{"name": "Text"}, {"name": "Topic"}],
                          templates=[{"name": "Cloze", "qfmt": "<div class=topic>{{Topic}}</div>{{cloze:Text}}",
                                      "afmt": "<div class=topic>{{Topic}}</div>{{cloze:Text}}"}],
                          css=_CSS, model_type=genanki.Model.CLOZE)
    decks: Dict[str, "genanki.Deck"] = {}
    n = 0
    _MEDIA.clear()
    out = out_dir or (K._domain_dir(domain) / "_export")
    _MEDIA_DIR[:] = [out / "anki_media"]
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        tid = d.get("id", f.stem)
        sec = secs.get(tid, "") or d.get("section", "") or "Other"
        name = f"{deck_root}::{domain}::{sec}"
        deck = decks.setdefault(name, genanki.Deck(_stable_id("deck", deck_root, domain, sec), name))
        tags = [re.sub(r"\W+", "_", x).strip("_") for x in (domain, sec, tid)]
        for c in d.get("cards", []):
            topic = html.escape(d.get("topic", tid))
            if c["type"] == "cloze":
                note = genanki.Note(model=cloze, fields=[_cloze_html(c["text"]), topic], tags=tags,
                                    guid=genanki.guid_for(domain, tid, "cloze", c.get("guid") or c["text"]))
            elif c["type"] == "code":
                note = genanki.Note(model=code, fields=[_code_html(c["front"], c.get("lang", "python")),
                                                        _code_html(c["back"], "text", "output"), topic], tags=tags,
                                    guid=genanki.guid_for(domain, tid, "code", c["front"]))
            else:
                note = genanki.Note(model=basic, fields=[_md_html(c["front"]), _md_html(c["back"]), topic], tags=tags,
                                    guid=genanki.guid_for(domain, tid, "basic", c.get("guid") or c["front"]))
            deck.add_note(note)
            n += 1
    out.mkdir(parents=True, exist_ok=True)
    apkg = out / (apkg_name or f"{domain}_cards.apkg")
    pkg = genanki.Package(list(decks.values()))
    pkg.media_files = [str(p) for p in _MEDIA.values()]
    pkg.write_to_file(str(apkg))
    return (f"🃏 Anki package: {n} cards in {len(decks)} decks ({deck_root}::{domain}::<section>), "
            f"{len(_MEDIA)} code pictures\n   📦 {apkg}\n"
            f"   Double-click the file (or Anki → File → Import). Importing again later updates the cards, "
            f"your review history is kept.")


def status(domain: str) -> str:
    pages = _pages(domain)
    cd = _cards_dir(domain)
    have = changed = cards = 0
    for p in pages:
        cf = cd / (re.sub(r"^\d+_", "", p.stem) + ".json")
        if cf.exists():
            d = json.loads(cf.read_text(encoding="utf-8"))
            have += 1
            cards += len(d.get("cards", []))
            if d.get("page_hash") != parse_page(p)["hash"]:
                changed += 1
    apkg = K._domain_dir(domain) / "_export" / f"{domain}_cards.apkg"
    return (f"🃏 {domain}: {have}/{len(pages)} pages have cards ({cards} cards) · {changed} pages changed since → "
            f"'--cards {domain}' redoes only those\n   Anki package: {'✅ ' + str(apkg) if apkg.exists() else 'not built yet'}")


def main(args: List[str]) -> None:
    def val(flag: str) -> str:
        i = args.index(flag)
        if i + 1 >= len(args) or args[i + 1].startswith("--"):
            raise SystemExit(f"❌ {flag} needs a domain, e.g. {flag} Python")
        return args[i + 1]
    try:
        if "--export" in args:
            say(export(val("--export")))
        elif "--cards" in args:
            say(make_cards(val("--cards"), val("--topic") if "--topic" in args else "", "--force" in args))
        elif "--anki" in args:
            say(build_anki(val("--anki")))
        elif "--all" in args:
            d = val("--all")
            say(export(d))
            say(make_cards(d, "", "--force" in args))
            say(build_anki(d))
        elif "--status" in args:
            say(status(val("--status")))
        else:
            say(__doc__)
    except KeyboardInterrupt:
        say("\n🛑 Stopped – finished pages are kept, the next run continues.")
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
