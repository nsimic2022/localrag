#!/usr/bin/env python3
"""
books_mcp_server.py  -  MCP server that converts PDF / EPUB / TXT books to Markdown (with OCR),
cleans them up and adds them to the RAG database.

Workflow
--------
  Input_Books/<domain>/book.pdf|epub|txt   ->   Documents/<domain>/book.md

  * Text books (programming, Linux, AI, Forex ...):
      - PDF: selectable text is taken directly; scanned pages -> Tesseract OCR;
        large screenshots (code / terminal) are additionally OCR-ed into ```text blocks.
      - EPUB: HTML -> Markdown (headings, code), images with code -> OCR (optional).
      - TXT: copied as Markdown.
  * Fitness / sport books (everything in Input_Books/fitness/... or with a clear fitness name in the root):
      - text + OCR as above
      - images are KEPT in Documents/fitness/.../<book>_images/ and inserted into the .md
      - if the vision model answers -> the exercise description is written to
        fitness_assets.db (exercise catalogue). If not -> simply skipped.

Books that are already converted (anywhere in Documents, by name) are skipped unless forced.

Usage
-----
  python books_mcp_server.py                   -> MCP server (stdio, for Jan)
  python books_mcp_server.py --check           -> environment check
  python books_mcp_server.py --pending         -> books waiting for conversion
  python books_mcp_server.py --dry-run         -> what would be done and in which category
  python books_mcp_server.py --convert-all [--force]
  python books_mcp_server.py --convert-single "file name.pdf" [--force]
  python books_mcp_server.py --move-done       -> move converted originals to Input_Done
  python books_mcp_server.py --add-figures [--domain Python] -> figures from the original PDFs into older .md
  python books_mcp_server.py --clean-existing [--domain Python] [--limit N] [--no-llm] [--force]
                                                -> clean existing .md (code, headers, headings) + re-add to RAG
  python books_mcp_server.py --clean-file "Documents\\Python\\x.md" [--force] [--no-llm] [--no-rag]
  python books_mcp_server.py --duplicates --domain Python   -> duplicate report + plan (moves nothing)
  python books_mcp_server.py --duplicates-apply             -> apply the approved plan
  python books_mcp_server.py --rejected-report  -> code Qwen could not fix
  python books_mcp_server.py --rag-missing      -> which .md are not in the RAG database yet
  python books_mcp_server.py --rag-ingest-missing -> add them (deletes nothing)
  (after every conversion the book is added to RAG automatically; RAG_AUTO_INGEST=0 turns it off)
  python books_mcp_server.py --vision-test      -> can the model read images
  python books_mcp_server.py --exercises        -> the same exercises across books
  python books_mcp_server.py --db-test          -> test of the fitness database (images stored as BLOB)
  python books_mcp_server.py --describe-pending -> add image descriptions later
  python books_mcp_server.py --export-image 12  -> extract an image from the database to a file
"""

from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import base64
import contextlib
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import warnings
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Logging  (stderr – never stdout, stdout is the MCP stdio channel!)
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("books-ocr")

SCRIPT_DIR = Path(__file__).resolve().parent
# scripts live in MCP\app\, the data (Documents, RAG_DB, …) in MCP\ – also works if the scripts are directly in MCP\
APP_DIR = Path(__file__).resolve().parent
ROOT_DIR = APP_DIR.parent if APP_DIR.name.lower() == "app" else APP_DIR

# ---------------------------------------------------------------------------
# Configuration (env var or default – folders next to the script)
# ---------------------------------------------------------------------------
def _dir(new: str, old: str) -> Path:
    """English folder name; the old Serbian one is used only if it still exists and the new one does not."""
    n, o = ROOT_DIR / new, ROOT_DIR / old
    return o if (o.exists() and not n.exists()) else n


INPUT_DIR = Path(os.environ.get("INPUT_DIR", str(_dir("Input_Books", "Ulaz_Knjige"))))
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR", str(_dir("Documents", "Dokumenti"))))
DONE_DIR = Path(os.environ.get("DONE_DIR", str(_dir("Input_Done", "Ulaz_Gotovo"))))
TESSERACT_CMD = os.environ.get("TESSERACT_CMD", r"C:\Program Files\Tesseract-OCR\tesseract.exe")
OCR_LANG = os.environ.get("OCR_LANG", "auto")            # "auto" = eng (+ srp_latn if installed)
OCR_SCREENSHOTS = os.environ.get("OCR_SCREENSHOTS", "1") == "1"   # OCR of images with code in text books
CLEAN = os.environ.get("CLEAN", os.environ.get("SREDI", "1")) == "1"                  # .md cleanup (code, headers, headings) – clean_md.py
CLEAN_LLM = os.environ.get("CLEAN_LLM", os.environ.get("SREDI_LLM", "auto"))              # "auto" | "1" | "0": broken code -> Qwen (indentation only)
CLEAN_PEP8 = os.environ.get("CLEAN_PEP8", os.environ.get("SREDI_PEP8", "1")) == "1"
CLEAN_PARALLEL = int(os.environ.get("CLEAN_PARALLEL", os.environ.get("SREDI_PARALLEL", "6")))
CLEAN_MARKERS = os.environ.get("CLEAN_MARKERS", os.environ.get("SREDI_OZNACI", "1")) == "1"   # <!-- code-not-fixed --> before a block Qwen did not fix
VISION = os.environ.get("VISION", "auto")                # "auto" | "off"
JAN_API_URL = os.environ.get("JAN_API_URL", "http://127.0.0.1:1337/v1/chat/completions")
JAN_MODEL = os.environ.get("JAN_MODEL", "")              # empty = pick the vision model automatically
JAN_API_KEY = os.environ.get("JAN_API_KEY", "")

# Subfolders of Input_Books that mean "book whose images must be kept"
FITNESS_FOLDERS = {
    s.strip().lower()
    for s in os.environ.get(
        "FITNESS_FOLDERS",
        "fitness,fitnes,sport,training,trening,gym,teretana,yoga,joga,pilates,exercise,exercises,vezbe,vežbe,nutrition,ishrana,health,zdravlje",
    ).split(",")
    if s.strip()
}
# Only for files directly in the Input_Books root: clear fitness words (whole words)
FITNESS_NAME_RE = re.compile(
    r"\b(fitness|fitnes|bodybuilding|teretana|trening|vežbe|vezbe|kettlebell|calisthenics|"
    r"crossfit|pilates|yoga|joga|stretching|strength training|weight training|gym|muscle|mišić\w*)\b",
    re.IGNORECASE,
)

SUPPORTED = (".pdf", ".epub", ".txt", ".html", ".htm", ".py", ".sh", ".bash", ".ipynb")
CODE_SOURCES = {".py": "python", ".sh": "bash", ".bash": "bash"}
_EXACT_NAME_SOURCES = {".py", ".sh", ".bash", ".ipynb", ".html", ".htm"}
# figures (diagrams, screenshots, charts) from programming books -> <book>_images\ + a link in the .md
FIGURES = os.environ.get("FIGURES", "1") != "0"
PDF_ENGINE = os.environ.get("PDF_ENGINE", "standard").strip().lower()    # "standard" (PyMuPDF + Tesseract) | "docling"
DOCLING_BATCH = int(os.environ.get("DOCLING_BATCH", "20"))                # pages per Docling call (memory, progress)
FIGURE_MIN_PX = int(os.environ.get("FIGURE_MIN_PX", "220"))      # smaller images are icons/ornaments
FIGURE_MAX_PER_BOOK = int(os.environ.get("FIGURE_MAX_PER_BOOK", "400"))
_CAPTION_RE = re.compile(r"^\s*((?:Figure|Fig\.|Slika|Image|Diagram|Chart)\s*\d+(?:[.\-–]\d+)*[.:]?\s*.{0,160})$", re.I | re.M)
TEXT_THRESHOLD = 60          # min. characters for a page to count as "has text"
BIG_IMAGE_RATIO = 0.12       # image >= 12% of the page area = "large image"
FITNESS_DB = OUTPUT_DIR / "fitness" / "fitness_assets.db"
RUN_LOG = OUTPUT_DIR / "_conversion.log"   # .log – so Local-Rag does not ingest it as a document

# Automatic ingestion of new .md into the Local-Rag database (mcp-local-rag, same database as in Jan)
RAG_AUTO_INGEST = os.environ.get("RAG_AUTO_INGEST", "1") == "1"
RAG_DB_PATH = Path(os.environ.get("RAG_DB_PATH", str(_dir("RAG_DB", "RAG_Baza"))))
RAG_CACHE_DIR = Path(os.environ.get("RAG_CACHE_DIR", str(_dir("Models", "Modeli"))))
RAG_MODEL_NAME = os.environ.get("RAG_MODEL_NAME", "Xenova/multilingual-e5-large")     # must be the same model the database was built with
def _db_dtype(db: Path, default: str = "q8") -> str:
    """Precision the database was built with (RAG_DB/_model.json) – used when RAG_DTYPE is not set."""
    with contextlib.suppress(Exception):
        return json.loads((db / "_model.json").read_text(encoding="utf-8")).get("RAG_DTYPE") or default
    return default


RAG_DTYPE = os.environ.get("RAG_DTYPE") or _db_dtype(RAG_DB_PATH)
RAG_NPX = os.environ.get("RAG_NPX", "")                    # full path to npx(.cmd) if it is not on PATH

# ---------------------------------------------------------------------------
# Optional dependencies (the server starts without them and reports what is missing)
# ---------------------------------------------------------------------------
MCPServerClass = None
MCP_FLAVOR = ""
for _mod, _cls in (
    ("mcp.server.mcpserver", "MCPServer"),   # mcp >= 2.0
    ("mcp.server.fastmcp", "FastMCP"),       # mcp 1.x
    ("fastmcp", "FastMCP"),                  # samostalni fastmcp paket
):
    try:
        MCPServerClass = getattr(__import__(_mod, fromlist=[_cls]), _cls)
        MCP_FLAVOR = f"{_mod}.{_cls}"
        break
    except Exception:
        continue
MCP_AVAILABLE = MCPServerClass is not None

sys.path.insert(0, str(SCRIPT_DIR))
try:
    import clean_md
except Exception:
    clean_md = None

fitz = None
try:
    import pymupdf as fitz  # new name (no deprecation warning)
except Exception:
    try:
        import fitz  # type: ignore  # old name
    except Exception:
        fitz = None
if fitz is not None:
    # keep MuPDF messages off stdout (it would break the MCP stdio channel)
    with contextlib.suppress(Exception):
        fitz.TOOLS.mupdf_display_errors(False)
    with contextlib.suppress(Exception):
        fitz.TOOLS.mupdf_display_warnings(False)
    with contextlib.suppress(Exception):
        fitz.set_messages(pylogging=True)

try:
    import pytesseract
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
except Exception:
    pytesseract = None

try:
    from PIL import Image, ImageOps, ImageStat
    Image.MAX_IMAGE_PIXELS = None
except Exception:
    Image = None  # type: ignore

try:
    import ebooklib
    from ebooklib import epub
except Exception:
    ebooklib = None  # type: ignore
    epub = None  # type: ignore
try:
    from bs4 import BeautifulSoup, Comment, Declaration, Doctype, ProcessingInstruction
    with contextlib.suppress(Exception):
        from bs4 import XMLParsedAsHTMLWarning
        warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)   # EPUB is XHTML – html.parser is fine
except Exception:
    BeautifulSoup = None  # type: ignore
try:
    from markdownify import markdownify as html2md
except Exception:
    html2md = None  # type: ignore


# ===================================================================
#  DATA
# ===================================================================

@dataclass
class ConversionResult:
    filename: str
    output_path: str = ""
    format: str = ""
    category: str = "text"        # "text" | "fitness"
    pages: int = 0
    text_pages: int = 0
    ocr_pages: int = 0
    screenshot_ocr: int = 0
    images_saved: int = 0
    vision_described: int = 0
    duration_sec: float = 0.0
    success: bool = False
    skipped: bool = False
    error: str = ""
    rag: str = ""                  # "ok" / reason why it was not added to RAG
    cleaned: str = ""              # short cleanup statistics
    engine: str = ""               # "docling" when the Docling PDF engine made it


# ===================================================================
#  HELPERS
# ===================================================================


def _status_line(text: str, indent: int = 3) -> None:
    """One progress line that overwrites itself (\\r) – cut to the window width so it does not wrap."""
    try:
        import shutil
        w = max(40, shutil.get_terminal_size((100, 20)).columns - 1)
    except Exception:
        w = 99
    t = " " * indent + str(text).replace("\n", " ")
    if len(t) > w:
        t = t[:indent] + "…" + t[-(w - indent - 1):]
    print("\r" + t.ljust(w), end="", file=sys.stderr, flush=True)


def _norm(name: str) -> str:
    """Normalised key for comparing names (letters and digits only, lower case)."""
    return re.sub(r"[^0-9a-z]", "", name.lower())


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w\-.]", "_", name).strip("._") or "book"
    return cleaned[:150]


def _tesseract_ok() -> bool:
    if pytesseract is None:
        return False
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


_OCR_LANG_CACHE: Optional[str] = None


def _ocr_lang() -> str:
    global _OCR_LANG_CACHE
    if _OCR_LANG_CACHE:
        return _OCR_LANG_CACHE
    if OCR_LANG != "auto":
        _OCR_LANG_CACHE = OCR_LANG
        return OCR_LANG
    langs = ["eng"]
    with contextlib.suppress(Exception):
        installed = set(pytesseract.get_languages(config=""))
        if "srp_latn" in installed:
            langs.append("srp_latn")
    _OCR_LANG_CACHE = "+".join(langs)
    return _OCR_LANG_CACHE


def _prep_for_ocr(img):
    """Grayscale + autocontrast; dark (terminal) screenshots are inverted."""
    g = img.convert("L")
    with contextlib.suppress(Exception):
        if ImageStat.Stat(g).mean[0] < 110:
            g = ImageOps.invert(g)
    return ImageOps.autocontrast(g, cutoff=1)


def _ocr_image(img, psm: int = 6, min_conf: float = 0) -> str:
    """OCR of an image. If min_conf > 0, returns "" when the average word confidence is low
    (illustrations, photos and ornaments produce garbage)."""
    try:
        prepped = _prep_for_ocr(img)
        if min_conf <= 0:
            return pytesseract.image_to_string(prepped, lang=_ocr_lang(), config=f"--psm {psm}").strip()
        d = pytesseract.image_to_data(prepped, lang=_ocr_lang(), config=f"--psm {psm}",
                                      output_type=pytesseract.Output.DICT)
    except Exception as exc:
        logger.warning("OCR error: %s", exc)
        return ""
    words = [(w, float(c)) for w, c in zip(d["text"], d["conf"]) if str(w).strip() and float(c) >= 0]
    good = [w for w, c in words if c >= 60 and len(re.sub(r"\W", "", w)) >= 2]
    if not words or len(good) < 3 or sum(c for _, c in words) / len(words) < min_conf:
        return ""
    lines: Dict[tuple, List[str]] = {}
    for i, w in enumerate(d["text"]):
        if str(w).strip():
            lines.setdefault((d["block_num"][i], d["par_num"][i], d["line_num"][i]), []).append(w)
    return "\n".join(" ".join(ws) for ws in lines.values()).strip()


def _pix_to_pil(pix):
    return Image.open(io.BytesIO(pix.tobytes("png")))


def _detect_category(src: Path, root: Optional[Path] = None) -> str:
    rel = src.relative_to(root or INPUT_DIR)
    folders = [p.lower() for p in rel.parts[:-1]]
    if any(f in FITNESS_FOLDERS for f in folders):
        return "fitness"
    if not folders and FITNESS_NAME_RE.search(src.stem.replace("_", " ").replace("-", " ")):
        return "fitness"
    return "text"


def _output_path(src: Path, category: str, root: Optional[Path] = None) -> Path:
    rel = src.relative_to(root or INPUT_DIR)
    parent = Path(*rel.parts[:-1]) if len(rel.parts) > 1 else Path()
    stem = rel.stem
    if src.suffix.lower() in _EXACT_NAME_SOURCES:      # main.py / index.html are common names: keep the extension
        stem = f"{rel.stem}_{src.suffix.lower().lstrip('.')}"
    out = OUTPUT_DIR / parent / (_safe_filename(stem) + ".md")
    if category == "fitness" and not any(p.lower() in FITNESS_FOLDERS for p in parent.parts):
        out = OUTPUT_DIR / "fitness" / parent / (_safe_filename(rel.stem) + ".md")
    return out


def _existing_md_index() -> Dict[str, Path]:
    """All .md in OUTPUT_DIR (recursive) by normalised name – so nothing is converted twice."""
    idx: Dict[str, Path] = {}
    if OUTPUT_DIR.exists():
        for p in OUTPUT_DIR.rglob("*.md"):
            if "_Knowledge" not in p.parts:          # the knowledge pages are not books
                idx.setdefault(_norm(p.stem), p)
    return idx


def _list_input_files() -> List[Path]:
    if not INPUT_DIR.exists():
        return []
    return sorted(
        p for p in INPUT_DIR.rglob("*")
        if p.is_file() and p.suffix.lower() in SUPPORTED and not p.name.startswith(("~", "."))
    )


def _append_run_log(line: str) -> None:
    with contextlib.suppress(Exception):
        RUN_LOG.parent.mkdir(parents=True, exist_ok=True)
        with RUN_LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}\n")


# ===================================================================
#  VISION (optional, fitness books only)
# ===================================================================

class JanVision:
    """OpenAI-compatible chat API (Qwen server or Jan). Checked once per run."""

    def __init__(self) -> None:
        self.model: Optional[str] = None
        self.reason = ""
        if VISION == "off":
            self.reason = "VISION=off"
            return
        base = JAN_API_URL.split("/v1/")[0]
        try:
            data = self._http("GET", f"{base}/v1/models", timeout=4)
            ids = [m.get("id", "") for m in data.get("data", [])]
        except Exception as exc:
            self.reason = f"The API is not reachable at {base} ({type(exc).__name__}) – is the LLM server running?"
            return
        if JAN_MODEL:
            self.model = JAN_MODEL
        else:
            vis = [i for i in ids if re.search(r"(vl|vision|llava|gemma-?[34]|pixtral|minicpm-v|moondream|qwen-?3[._][5-9]|qwen-?[4-9])", i, re.I)]
            if vis:
                self.model = vis[0]
            else:
                self.reason = f"no vision model on the server (models: {', '.join(ids) or 'none'}) – set JAN_MODEL"

    @property
    def enabled(self) -> bool:
        return self.model is not None

    @staticmethod
    def _http(method: str, url: str, payload: Optional[dict] = None, timeout: float = 180):
        headers = {"Content-Type": "application/json"}
        if JAN_API_KEY:
            headers["Authorization"] = f"Bearer {JAN_API_KEY}"
        req = urllib.request.Request(
            url, method=method, headers=headers,
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # localhost without a proxy
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def describe(self, png_bytes: bytes, page_text: str = "") -> dict:
        prompt = (
            "This is an image from a fitness/sports book. Return ONLY a JSON object with the fields: "
            '"exercise_name" (exercise name in English, or null if it is not an exercise), '
            '"category" (muscle group or type: legs, chest, back, shoulders, arms, core, cardio, stretching, other), '
            '"muscles" (list of muscles), "equipment" (list of equipment), "description" (1-2 sentences). '
            f"Text from the same page for context: {page_text[:600]}"
        )
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png_bytes).decode()}},
                    {"type": "text", "text": prompt},
                ],
            }],
        }
        try:
            data = self._http("POST", JAN_API_URL, payload, timeout=180)
            content = data["choices"][0]["message"]["content"]
        except Exception as exc:
            return {"error": _http_error_text(exc)}
        return _parse_json_loose(content)


def _http_error_text(exc: Exception) -> str:
    """For HTTP errors also returns the text the server sent (why it refused)."""
    msg = f"{type(exc).__name__}: {exc}"
    body = ""
    with contextlib.suppress(Exception):
        body = exc.read().decode("utf-8", "replace")  # type: ignore[attr-defined]
    if body:
        with contextlib.suppress(Exception):
            j = json.loads(body)
            body = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else (j.get("message") or j.get("detail") or body)
        msg += f"\n           Server says: {str(body)[:500]}"
    return msg


def vision_test() -> str:
    """Step by step: list of models -> plain question -> question with an image."""
    from PIL import ImageDraw
    base = JAN_API_URL.split("/chat/completions")[0]
    L = [f"  Address:   {JAN_API_URL}", f"  API key:   {'set' if JAN_API_KEY else 'not set'}"]
    # 1) models
    try:
        ids = [m.get("id", "") for m in JanVision._http("GET", f"{base}/models", timeout=8).get("data", [])]
        L.append(f"  1) Models on the server: {', '.join(ids) or '(empty)'}")
    except Exception as exc:
        return "\n".join(["❌ The server does not answer", *L, f"  Error: {_http_error_text(exc)}"])
    model = JAN_MODEL or JanVision().model or (ids[0] if ids else "")
    if JAN_MODEL and JAN_MODEL not in ids:
        L.append(f"  ⚠️  JAN_MODEL='{JAN_MODEL}' is NOT in the list – use the exact name from the list above")
    L.append(f"     Using model: {model}")
    # 2) plain text
    t0 = time.time()
    try:
        d = JanVision._http("POST", JAN_API_URL, {"model": model, "max_tokens": 300, "messages": [
            {"role": "user", "content": "Reply with the single word: OK"}]}, timeout=120)
        txt = re.sub(r"<think>.*?</think>", "", d["choices"][0]["message"]["content"] or "", flags=re.S).strip()
        L.append(f"  2) Text:   ✅ answer {txt[:60]!r} ({time.time() - t0:.1f}s)")
    except Exception as exc:
        return "\n".join(["❌ Even a plain question (without an image) fails", *L, f"  Error: {_http_error_text(exc)}"])
    # 3) image
    img = Image.new("RGB", (520, 160), "white")
    dr = ImageDraw.Draw(img)
    try:
        from PIL import ImageFont
        dr.text((30, 40), "SQUAT 42", fill="black", font=ImageFont.load_default(size=64))
    except Exception:
        dr.text((30, 40), "SQUAT 42", fill="black")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    payload = {"model": model, "max_tokens": 300, "messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()}},
        {"type": "text", "text": "What exact text is written in this image? Answer with the text only."}]}]}
    t0 = time.time()
    try:
        d = JanVision._http("POST", JAN_API_URL, payload, timeout=180)
        answer = re.sub(r"<think>.*?</think>", "", d["choices"][0]["message"]["content"] or "", flags=re.S).strip()
    except Exception as exc:
        return "\n".join(["❌ Text works, but the server REFUSES the image", *L, f"  3) Image: {_http_error_text(exc)}"])
    L.append(f"  3) Image: answer {answer[:120]!r} ({time.time() - t0:.1f}s)")
    if "SQUAT" in answer.upper() and "42" in answer:
        return "\n".join(["✅ Vision WORKS – the model read the image", *L])
    return "\n".join(["⚠️  The model answered but did NOT read the image", *L])


def _parse_json_loose(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()   # Qwen3.x "thinking"
    for candidate in (text, *re.findall(r"\{.*\}", text, re.S)):
        try:
            val = json.loads(candidate)
            if isinstance(val, dict):
                return val
        except Exception:
            continue
    return {"raw": text[:500]}


_STOP_WORDS = {"the", "a", "an", "with", "and", "or", "exercise", "vezba", "vežba", "variation", "position"}


def _exercise_key(name: str) -> str:
    """Key for comparing exercise names across books: 'Back Squat (Barbell)' == 'barbell back squat'."""
    words = re.findall(r"[a-zčćšđž0-9]+", (name or "").lower())
    words = [w[:-1] if w.endswith("s") and len(w) > 3 else w for w in words if w not in _STOP_WORDS]
    return " ".join(sorted(words))


def _dhash(path: Path, size: int = 8) -> str:
    """Perceptual image hash – the same/similar image in two books gives a similar hash."""
    try:
        im = Image.open(path).convert("L").resize((size + 1, size), Image.LANCZOS)
        px = list(im.tobytes())
        bits = "".join("1" if px[r * (size + 1) + c] > px[r * (size + 1) + c + 1] else "0"
                       for r in range(size) for c in range(size))
        return f"{int(bits, 2):016x}"
    except Exception:
        return ""


def _hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1") if a and b else 64


_DB_COLUMNS = {
    "source_file": "TEXT", "page_index": "INTEGER", "exercise_name": "TEXT", "exercise_key": "TEXT",
    "category": "TEXT", "muscles": "TEXT", "equipment": "TEXT", "description": "TEXT",
    "image_path": "TEXT", "image_hash": "TEXT", "raw_json": "TEXT", "created_at": "TEXT",
    "image_data": "BLOB", "image_mime": "TEXT", "image_w": "INTEGER", "image_h": "INTEGER",
    "context_text": "TEXT", "md_path": "TEXT", "vision_status": "TEXT",
}


def _db() -> sqlite3.Connection:
    FITNESS_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(FITNESS_DB)
    conn.execute("CREATE TABLE IF NOT EXISTS exercises (id INTEGER PRIMARY KEY AUTOINCREMENT)")
    have = {r[1] for r in conn.execute("PRAGMA table_info(exercises)")}
    for col, typ in _DB_COLUMNS.items():
        if col not in have:
            conn.execute(f"ALTER TABLE exercises ADD COLUMN {col} {typ}")
    return conn


def _db_forget_book(source_file: str) -> None:
    """Before a book is converted again its old rows are removed (no duplicates)."""
    if not FITNESS_DB.exists():
        return
    with contextlib.suppress(Exception):
        with _db() as conn:
            conn.execute("DELETE FROM exercises WHERE source_file = ?", (source_file,))


def _meta_status(meta: Optional[dict]) -> str:
    if meta is None:
        return "pending"            # vision was not available – the description is added later
    if "error" in meta:
        return "error"
    return "ok"


def _db_save(source_file: str, page: int, image_path: Path, meta: Optional[dict],
             context: str = "", md_path: Optional[Path] = None) -> None:
    """Stores the image (the file itself as BLOB + hash + size) and the exercise description (if any)."""
    try:
        meta_d = meta or {}
        j = lambda v: ", ".join(map(str, v)) if isinstance(v, list) else (v or "")
        name = meta_d.get("exercise_name") or ""
        data = image_path.read_bytes()
        w = h = 0
        with contextlib.suppress(Exception):
            w, h = Image.open(io.BytesIO(data)).size
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
                ".webp": "image/webp", ".svg": "image/svg+xml"}.get(image_path.suffix.lower(), "application/octet-stream")
        with _db() as conn:
            conn.execute(
                "INSERT INTO exercises (source_file, page_index, exercise_name, exercise_key, category, muscles, "
                "equipment, description, image_path, image_hash, raw_json, created_at, image_data, image_mime, "
                "image_w, image_h, context_text, md_path, vision_status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (source_file, page, name, _exercise_key(name), meta_d.get("category") or "",
                 j(meta_d.get("muscles")), j(meta_d.get("equipment")), meta_d.get("description") or "",
                 str(image_path), _dhash(image_path), json.dumps(meta_d, ensure_ascii=False) if meta else "",
                 datetime.now().isoformat(timespec="seconds"), sqlite3.Binary(data), mime, w, h,
                 (context or "")[:1500], str(md_path) if md_path else "", _meta_status(meta)),
            )
    except Exception as exc:
        logger.error("Fitness database: %s", exc)


def describe_pending(limit: int = 0, progress=None, retry_errors: bool = True) -> str:
    """Sends images without a description to the vision model, stores the description
    and adds it below the image in the .md file. Continues where it stopped."""
    if not FITNESS_DB.exists():
        return f"The fitness database does not exist yet ({FITNESS_DB})."
    vision = JanVision()
    if not vision.enabled:
        return f"⚪ Vision not available: {vision.reason}"
    states = ("pending", "error") if retry_errors else ("pending",)
    with _db() as conn:
        q = f"SELECT id, source_file, image_path, image_data, context_text, md_path FROM exercises " \
            f"WHERE vision_status IN ({','.join('?' * len(states))}) ORDER BY id"
        rows = conn.execute(q + (f" LIMIT {int(limit)}" if limit else ""), states).fetchall()
    ok = bad = 0
    for n, (rid, src, ipath, blob, ctx, md_path) in enumerate(rows, 1):
        if progress:
            progress(f"image {n}/{len(rows)}")
        png = _to_png(blob) if blob else None
        meta = vision.describe(png, ctx or "") if png else {"error": "the image cannot be read"}
        st = _meta_status(meta)
        name = meta.get("exercise_name") or ""
        j = lambda v: ", ".join(map(str, v)) if isinstance(v, list) else (v or "")
        with _db() as conn:
            conn.execute(
                "UPDATE exercises SET exercise_name=?, exercise_key=?, category=?, muscles=?, equipment=?, "
                "description=?, raw_json=?, vision_status=? WHERE id=?",
                (name, _exercise_key(name), meta.get("category") or "", j(meta.get("muscles")),
                 j(meta.get("equipment")), meta.get("description") or "", json.dumps(meta, ensure_ascii=False), st, rid))
        if st == "ok":
            ok += 1
            _md_insert_caption(md_path, ipath, _vision_caption(meta))
        else:
            bad += 1
    left = 0
    with _db() as conn:
        left = conn.execute("SELECT COUNT(*) FROM exercises WHERE vision_status IN ('pending','error')").fetchone()[0]
    return f"👁 Described: {ok} · error: {bad} · still without a description: {left} (model {vision.model})"


def _md_insert_caption(md_path: str, image_path: str, caption: str) -> None:
    if not (md_path and caption and Path(md_path).exists()):
        return
    try:
        p = Path(md_path)
        ip = Path(image_path)
        marker = f"<{ip.parent.name}/{ip.name}>)"
        lines = p.read_text(encoding="utf-8").split("\n")
        for i, line in enumerate(lines):
            if marker in line:
                if i + 1 < len(lines) and lines[i + 1].startswith("> "):
                    return  # already described
                lines[i + 1:i + 1] = caption.rstrip("\n").split("\n")
                p.write_text("\n".join(lines), encoding="utf-8")
                return
    except Exception as exc:
        logger.warning("Cannot add the description to %s: %s", md_path, exc)


def test_fitness_db_fn() -> str:
    """Database check: integrity, can every image be opened, hash, files."""
    if not FITNESS_DB.exists():
        return f"The fitness database does not exist yet ({FITNESS_DB})."
    L = ["=" * 60, f"  🧪 DATABASE TEST  {FITNESS_DB}", "=" * 60]
    errors = 0
    with _db() as conn:
        integ = conn.execute("PRAGMA integrity_check").fetchone()[0]
        L.append(f"  SQLite integrity:         {'✅' if integ == 'ok' else '❌'} {integ}")
        errors += integ != "ok"
        total = conn.execute("SELECT COUNT(*) FROM exercises").fetchone()[0]
        books = conn.execute("SELECT COUNT(DISTINCT source_file) FROM exercises").fetchone()[0]
        size = sum(len(r[0] or b"") for r in conn.execute("SELECT image_data FROM exercises"))
        L.append(f"  Images in the database:   {total}  iz {books} books  ({size / 1_048_576:.1f} MB)")
        for st, c in conn.execute("SELECT COALESCE(vision_status,'?'), COUNT(*) FROM exercises GROUP BY 1"):
            L.append(f"     vision_status={st:<8} {c}")
        bad_blob, bad_hash, missing_file, missing_md = [], [], 0, 0
        for rid, data, h, ipath, md in conn.execute(
                "SELECT id, image_data, image_hash, image_path, md_path FROM exercises"):
            try:
                im = Image.open(io.BytesIO(data))
                im.load()
            except Exception:
                bad_blob.append(rid)
                continue
            tmp = io.BytesIO()
            im.convert("RGB").save(tmp, "PNG")
            with contextlib.suppress(Exception):
                tmp_path = FITNESS_DB.parent / ".hash_test.png"
                tmp_path.write_bytes(data)
                if h and _hamming(_dhash(tmp_path), h) > 2:
                    bad_hash.append(rid)
                tmp_path.unlink()
            if ipath and not Path(ipath).exists():
                missing_file += 1
            if md and not Path(md).exists():
                missing_md += 1
        L.append(f"  Images from BLOB open:    {'✅' if not bad_blob else '❌ ' + str(bad_blob[:20])}")
        L.append(f"  Hash matches the image:   {'✅' if not bad_hash else '❌ ' + str(bad_hash[:20])}")
        L.append(f"  Image also on disk:       {'✅' if not missing_file else f'⚠️  {missing_file} files deleted (they exist in the database)'}")
        L.append(f"  .md file exists:          {'✅' if not missing_md else f'⚠️  {missing_md} missing'}")
        errors += len(bad_blob) + len(bad_hash)
        dup = conn.execute("SELECT COUNT(*) FROM (SELECT source_file, image_path, COUNT(*) c FROM exercises "
                           "GROUP BY 1,2 HAVING c > 1)").fetchone()[0]
        L.append(f"  Duplicates (same image 2x): {'✅ 0' if not dup else '❌ ' + str(dup)}")
        errors += dup
    L += ["=" * 60, "  ✅ THE DATABASE IS OK" if not errors else f"  ❌ {errors} problems", "=" * 60]
    return "\n".join(L)


def export_image(row_id: int, dest_dir: Optional[Path] = None) -> str:
    """Extracts an image from the database to a file (proof that it really is in the database)."""
    with _db() as conn:
        r = conn.execute("SELECT image_data, image_mime, exercise_name FROM exercises WHERE id=?", (row_id,)).fetchone()
    if not r:
        return f"No row {row_id}."
    ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(r[1], ".bin")
    d = dest_dir or (FITNESS_DB.parent / "_db_export")
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"{row_id}_{_safe_filename(r[2] or 'image')}{ext}"
    out.write_bytes(r[0])
    return str(out)


def exercise_overview(min_books: int = 2, limit: int = 60) -> str:
    """The same exercises across books (by name) + nearly identical images (by hash)."""
    if not FITNESS_DB.exists():
        return f"The fitness database does not exist yet ({FITNESS_DB})."
    with _db() as conn:
        rows = conn.execute("SELECT id, source_file, page_index, exercise_name, exercise_key, category, "
                            "image_path, image_hash FROM exercises WHERE exercise_key != ''").fetchall()
    groups: Dict[str, list] = {}
    for r in rows:
        groups.setdefault(r[4], []).append(r)
    multi = sorted(((k, v) for k, v in groups.items() if len({x[1] for x in v}) >= min_books),
                   key=lambda kv: -len({x[1] for x in kv[1]}))
    L = [f"🏋️ Catalogue: {len(rows)} recognised exercise images · {len(groups)} different exercises · "
         f"{len(multi)} appears in {min_books}+ books", ""]
    for k, v in multi[:limit]:
        books = sorted({x[1] for x in v})
        L.append(f"• {v[0][3]}  [{v[0][5] or '-'}]  – {len(books)} books: " + "; ".join(
            f"{b} (p. {', '.join(str(x[2]) for x in v if x[1] == b)})" for b in books))
    # visually identical images in different books
    pairs = []
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            if rows[i][1] != rows[j][1] and _hamming(rows[i][7], rows[j][7]) <= 6:
                pairs.append((rows[i], rows[j]))
    if pairs:
        L += ["", f"🖼  Nearly identical images in different books: {len(pairs)}"]
        for a, b in pairs[:limit]:
            L.append(f"  {a[3] or '?'} ({a[1]} s.{a[2]})  ≈  {b[3] or '?'} ({b[1]} s.{b[2]})")
    return "\n".join(L)


def _vision_caption(meta: dict) -> str:
    if not meta or "error" in meta:
        return ""
    if "raw" in meta:
        return f"> {meta['raw'][:300]}\n"
    bits = []
    if meta.get("exercise_name"):
        bits.append(f"**Exercise:** {meta['exercise_name']}")
    if meta.get("category"):
        bits.append(f"**Group:** {meta['category']}")
    m = meta.get("muscles")
    if m:
        bits.append("**Muscles:** " + (", ".join(m) if isinstance(m, list) else str(m)))
    e = meta.get("equipment")
    if e:
        bits.append("**Equipment:** " + (", ".join(e) if isinstance(e, list) else str(e)))
    line = " · ".join(bits)
    if meta.get("description"):
        line += ("\n> " if line else "> ") + str(meta["description"])
    return f"> {line}\n" if line else ""


# ===================================================================
#  PDF
# ===================================================================

class PDFConverter:
    def __init__(self, ocr: bool, vision: Optional[JanVision]):
        self.ocr = ocr
        self.vision = vision

    def convert(self, src: Path, dst: Path, category: str, res: ConversionResult, progress=None) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        doc = fitz.open(str(src))
        if doc.needs_pass:
            raise RuntimeError("The PDF is password protected (encrypted)")
        res.pages = len(doc)
        assets = dst.parent / (dst.name.split(".md")[0] + "_images")
        final_md = dst.parent / (dst.name.split(".md")[0] + ".md")
        parts: List[str] = [f"# {src.stem}\n\n_Source: {src.name} · {res.pages} pages · converted {datetime.now():%Y-%m-%d}_\n"]

        for i in range(res.pages):
            if progress:
                progress(f"page {i + 1}/{res.pages}")
            page = doc[i]
            text = page.get_text("text", sort=True).strip()
            if CLEAN and clean_md is not None and len(text) >= TEXT_THRESHOLD:
                with contextlib.suppress(Exception):
                    text = clean_md.pdf_page_text(page).strip() or text   # code by font + indentation
            area = abs(page.rect) or 1
            big_rects = []
            with contextlib.suppress(Exception):
                seen = set()
                for info in page.get_image_info():
                    r = fitz.Rect(info["bbox"]) & page.rect
                    key = tuple(round(v) for v in r)
                    if not r.is_empty and abs(r) / area >= BIG_IMAGE_RATIO and key not in seen:
                        seen.add(key)
                        big_rects.append(r)

            block = [f"\n\n<!-- page {i + 1} -->\n"]
            # --- text or OCR of the whole page ---
            if len(text) >= TEXT_THRESHOLD:
                block.append(text)
                res.text_pages += 1
            elif self.ocr:
                pix = page.get_pixmap(matrix=fitz.Matrix(300 / 72, 300 / 72))
                ocr_text = _ocr_image(_pix_to_pil(pix))
                if ocr_text:
                    block.append(ocr_text)
                    res.ocr_pages += 1
                elif text:
                    block.append(text)
            elif text:
                block.append(text)

            # --- images ---
            if category == "fitness":
                rects = big_rects
                if not rects and len(text) < TEXT_THRESHOLD and len(page.get_drawings()) > 30:
                    rects = [page.rect]  # vector drawing without text -> the whole page
                for k, r in enumerate(rects[:6]):
                    assets.mkdir(parents=True, exist_ok=True)
                    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=r)
                    name = f"s{i + 1:04d}_{k + 1}.png"
                    pix.save(str(assets / name))
                    res.images_saved += 1
                    block.append(f"\n\n![page {i + 1} image {k + 1}](<{assets.name}/{name}>)\n")
                    meta = None
                    if self.vision and self.vision.enabled:
                        meta = self.vision.describe(pix.tobytes("png"), text)
                        cap = _vision_caption(meta)
                        if cap:
                            block.append(cap)
                            res.vision_described += 1
                    _db_save(src.name, i + 1, assets / name, meta, context=text, md_path=final_md)
            elif len(text) >= TEXT_THRESHOLD:
                # text page with a large image: code/terminal screenshot -> OCR text; diagram -> saved figure
                caps = _CAPTION_RE.findall(text)
                for k, r in enumerate(big_rects[:4]):
                    shot = ""
                    if self.ocr and OCR_SCREENSHOTS:
                        pix = page.get_pixmap(matrix=fitz.Matrix(300 / 72, 300 / 72), clip=r)
                        shot = _ocr_image(_pix_to_pil(pix), min_conf=65)
                    if len(shot) >= 20 and shot[:80] not in text and _looks_like_code(shot):
                        block.append(f"\n\n```text\n{shot}\n```\n")
                        res.screenshot_ocr += 1
                    elif FIGURES and res.images_saved < FIGURE_MAX_PER_BOOK:
                        pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), clip=r)
                        if min(pix.width, pix.height) < FIGURE_MIN_PX:
                            continue
                        assets.mkdir(parents=True, exist_ok=True)
                        name = f"f{i + 1:04d}_{k + 1}.png"
                        pix.save(str(assets / name))
                        res.images_saved += 1
                        cap = (caps[k] if k < len(caps) else "").strip()
                        block.append(_figure_md(name, assets.name, cap or f"page {i + 1} figure {k + 1}"))
                if FIGURES and category != "fitness":
                    for v, (r, cap) in enumerate(_vector_figures(page, big_rects)[:4]):
                        if res.images_saved >= FIGURE_MAX_PER_BOOK:
                            break
                        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=r)
                        assets.mkdir(parents=True, exist_ok=True)
                        name = f"f{i + 1:04d}_v{v + 1}.png"
                        pix.save(str(assets / name))
                        res.images_saved += 1
                        block.append(_figure_md(name, assets.name, cap))
            parts.append("".join(block))
        doc.close()
        dst.write_text("".join(parts) + "\n", encoding="utf-8")
        if FIGURES and assets.exists():
            with contextlib.suppress(Exception):
                (assets / ".vector_done").write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")


# ===================================================================
#  PDF with Docling (optional: tables, layout, better OCR – fast on an NVIDIA card)
# ===================================================================

_DOCLING = None


def _docling():
    """One Docling converter per process (loading its models takes a while). Models go to Models\\docling."""
    global _DOCLING
    if _DOCLING is None:
        os.environ.setdefault("HF_HOME", str(RAG_CACHE_DIR / "docling"))
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
        opts = PdfPipelineOptions()
        opts.do_ocr = os.environ.get("DOCLING_OCR", "1") == "1"         # only where a page has no text layer
        opts.do_table_structure = True
        with contextlib.suppress(Exception):
            opts.table_structure_options.do_cell_matching = True
        with contextlib.suppress(Exception):
            try:
                from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
            except ImportError:
                from docling.datamodel.pipeline_options import AcceleratorDevice, AcceleratorOptions
            opts.accelerator_options = AcceleratorOptions(device=AcceleratorDevice.AUTO, num_threads=os.cpu_count() or 4)
        _DOCLING = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
    return _DOCLING


class DoclingConverter:
    """Same output shape as PDFConverter: a title line, then '<!-- page N -->' + Markdown for every page."""

    def convert(self, src: Path, dst: Path, category: str, res: ConversionResult, progress=None) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        conv = _docling()
        with fitz.open(str(src)) as d:
            if d.needs_pass:
                raise RuntimeError("The PDF is password protected (encrypted)")
            res.pages = len(d)
        parts = [f"# {src.stem}\n\n_Source: {src.name} · {res.pages} pages · converted {datetime.now():%Y-%m-%d} with Docling_\n"]
        for a in range(1, res.pages + 1, DOCLING_BATCH):
            b = min(res.pages, a + DOCLING_BATCH - 1)
            if progress:
                progress(f"Docling pages {a}-{b}/{res.pages}")
            doc = conv.convert(str(src), page_range=(a, b)).document
            for n in range(a, b + 1):
                md = doc.export_to_markdown(page_no=n, image_placeholder="", escape_underscores=False,
                                            escape_html=False).strip() if n in doc.pages else ""
                parts.append(f"\n\n<!-- page {n} -->\n{md}")
                if len(md) >= TEXT_THRESHOLD:
                    res.text_pages += 1
        res.engine = "docling"
        dst.write_text("".join(parts) + "\n", encoding="utf-8")


# ===================================================================
#  EPUB
# ===================================================================

class EPUBConverter:
    def __init__(self, ocr: bool, vision: Optional[JanVision]):
        self.ocr = ocr
        self.vision = vision

    def convert(self, src: Path, dst: Path, category: str, res: ConversionResult, progress=None) -> None:
        if epub is None or BeautifulSoup is None or html2md is None:
            raise RuntimeError("ebooklib / beautifulsoup4 / markdownify missing")
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            order, images, title = _epub_read_ebooklib(src)
        except Exception as exc:
            if isinstance(exc, zipfile.BadZipFile) or "zip" in str(exc).lower():
                raise RuntimeError("The EPUB is damaged (not a valid ZIP) – download the book again") from exc
            logger.warning("%s: ebooklib failed (%s) – using the fallback reader", src.name, exc)
            order, images, title = _epub_read_fallback(src)
        title = title or src.stem
        by_base = {PurePosixPath(k).name: v for k, v in images.items()}
        assets = dst.parent / (dst.name.split(".md")[0] + "_images")
        final_md = dst.parent / (dst.name.split(".md")[0] + ".md")
        parts: List[str] = [f"# {title}\n\n_Source: {src.name} · converted {datetime.now():%Y-%m-%d}_\n\n"]
        res.pages = len(order)
        img_counter = 0

        for n, item in enumerate(order, 1):
            if progress:
                progress(f"section {n}/{len(order)}")
            try:
                soup = BeautifulSoup(item.get_content().decode("utf-8", errors="replace"), "html.parser")
                for tag in soup(["style", "script", "nav", "header", "footer", "aside", "head"]):
                    tag.decompose()
                for node in soup.find_all(string=lambda x: isinstance(x, (Comment, Declaration, ProcessingInstruction, Doctype))):
                    node.extract()
                doc_dir = PurePosixPath(item.get_name()).parent

                for img in soup.find_all(["img", "image"]):
                    href = img.get("src") or img.get("xlink:href") or img.get("href") or ""
                    key = str(_posix_join(doc_dir, href.split("#")[0]))
                    it = images.get(key) or by_base.get(PurePosixPath(href).name)
                    if it is None:
                        img.decompose()
                        continue
                    data = it.get_content()
                    if category == "fitness":
                        wh = (0, 0)
                        with contextlib.suppress(Exception):
                            wh = Image.open(io.BytesIO(data)).size
                        if wh != (0, 0) and min(wh) < 150 or len(data) < 1_500:   # icons, ornaments
                            img.decompose()
                            continue
                        img_counter += 1
                        assets.mkdir(parents=True, exist_ok=True)
                        ext = PurePosixPath(it.get_name()).suffix or ".png"
                        name = f"img{img_counter:04d}{ext}"
                        (assets / name).write_bytes(data)
                        res.images_saved += 1
                        cap = ""
                        meta = None
                        ctx = img.find_parent().get_text(" ", strip=True)[:600] if img.find_parent() else ""
                        if self.vision and self.vision.enabled:
                            png = _to_png(data)
                            if png:
                                meta = self.vision.describe(png, ctx)
                                cap = _vision_caption(meta)
                                if cap:
                                    res.vision_described += 1
                        _db_save(src.name, n, assets / name, meta, context=ctx, md_path=final_md)
                        new = soup.new_tag("p")
                        new.string = f"@@IMG@@![{name}](<{assets.name}/{name}>)\n{cap}@@END@@"
                        img.replace_with(new)
                    else:
                        txt = ""
                        wh = (0, 0)
                        with contextlib.suppress(Exception):
                            pil = Image.open(io.BytesIO(data))
                            wh = pil.size
                            if self.ocr and OCR_SCREENSHOTS and len(data) >= 15_000 and pil.width >= 300 and pil.height >= 80:
                                txt = _ocr_image(pil, min_conf=65)
                        if len(txt) >= 20 and _looks_like_code(txt):
                            pre = soup.new_tag("pre")
                            pre.string = txt
                            img.replace_with(pre)
                            res.screenshot_ocr += 1
                        elif (FIGURES and min(wh) >= FIGURE_MIN_PX and len(data) >= 6_000
                              and res.images_saved < FIGURE_MAX_PER_BOOK):
                            img_counter += 1
                            assets.mkdir(parents=True, exist_ok=True)
                            ext = PurePosixPath(it.get_name()).suffix.lower() or ".png"
                            name = f"f{img_counter:04d}{ext}"
                            (assets / name).write_bytes(data)
                            res.images_saved += 1
                            cap = ""
                            fig = img.find_parent("figure")
                            if fig is not None and fig.find("figcaption") is not None:
                                cap = fig.find("figcaption").get_text(" ", strip=True)
                            if not cap:
                                near = img.find_next(string=_CAPTION_RE) or img.find_previous(string=_CAPTION_RE)
                                cap = str(near).strip() if near else ""
                            cap = cap or (img.get("alt") or "").strip() or f"figure {img_counter}"
                            new = soup.new_tag("p")
                            new.string = "@@IMG@@" + _figure_md(name, assets.name, cap[:200]).strip() + "@@END@@"
                            img.replace_with(new)
                        else:
                            img.decompose()

                text = html2md(str(soup), heading_style="ATX", bullets="-")
                text = re.sub(r"@@IMG@@(.*?)@@END@@", lambda m: m.group(1).replace("\\", ""), text, flags=re.S)
                text = re.sub(r"\n{3,}", "\n\n", text).strip()
                if text:
                    parts.append(text + "\n\n")
                    res.text_pages += 1
            except Exception as exc:
                logger.warning("%s: section %d skipped (%s)", src.name, n, exc)
        dst.write_text("".join(parts), encoding="utf-8")


class _ZipItem:
    """Minimal stand-in for an ebooklib item (fallback EPUB reader)."""

    def __init__(self, zf: zipfile.ZipFile, name: str):
        self._zf, self._name = zf, name

    def get_name(self) -> str:
        return self._name

    def get_content(self) -> bytes:
        return self._zf.read(self._name)


def _epub_read_ebooklib(src: Path):
    book = epub.read_epub(str(src), options={"ignore_ncx": True})
    docs = {it.get_id(): it for it in book.get_items_of_type(ebooklib.ITEM_DOCUMENT)}
    order = [docs[sid] for sid, _ in book.spine if sid in docs]
    order += [it for it in docs.values() if it not in order]
    images = {}
    for it in book.get_items():
        if it.get_type() in (ebooklib.ITEM_IMAGE, getattr(ebooklib, "ITEM_COVER", -1)) or \
                (it.media_type or "").startswith("image/"):
            images[str(PurePosixPath(it.get_name()))] = it
    title = ""
    with contextlib.suppress(Exception):
        t = book.get_metadata("DC", "title")
        if t and t[0][0]:
            title = t[0][0]
    return order, images, title


def _epub_read_fallback(src: Path):
    """Reads the EPUB directly as a ZIP: skips files that are listed but missing."""
    zf = zipfile.ZipFile(src)
    names = set(zf.namelist())
    opf_path, title = "", ""
    with contextlib.suppress(Exception):
        cont = BeautifulSoup(zf.read("META-INF/container.xml"), "html.parser")
        opf_path = cont.find("rootfile")["full-path"]
    if not opf_path:
        opf_path = next((n for n in names if n.lower().endswith(".opf")), "")
    order: list = []
    if opf_path in names:
        opf = BeautifulSoup(zf.read(opf_path), "html.parser")
        base = PurePosixPath(opf_path).parent
        manifest = {}
        for it in opf.find_all("item"):
            href = str(_posix_join(base, (it.get("href") or "").split("#")[0]))
            manifest[it.get("id")] = (href, (it.get("media-type") or ""))
        for ref in opf.find_all("itemref"):
            href, mt = manifest.get(ref.get("idref"), ("", ""))
            if href in names and ("html" in mt or href.lower().endswith((".xhtml", ".html", ".htm"))):
                order.append(_ZipItem(zf, href))
        with contextlib.suppress(Exception):
            title = (opf.find("dc:title") or opf.find("title")).get_text(strip=True)
    seen = {i.get_name() for i in order}
    order += [_ZipItem(zf, n) for n in sorted(names)
              if n.lower().endswith((".xhtml", ".html", ".htm")) and n not in seen
              and not re.search(r"(^|/)(nav|toc)\.x?html?$", n, re.I)]
    images = {n: _ZipItem(zf, n) for n in names
              if n.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"))}
    if not order:
        raise RuntimeError("no readable text in the EPUB")
    return order, images, title


def _posix_join(base: PurePosixPath, href: str) -> PurePosixPath:
    parts: List[str] = []
    for p in (base / href).parts:
        if p == "..":
            if parts:
                parts.pop()
        elif p not in (".", ""):
            parts.append(p)
    return PurePosixPath(*parts) if parts else PurePosixPath(".")


def _to_png(data: bytes) -> Optional[bytes]:
    if Image is None:
        return None
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        im.thumbnail((1280, 1280))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()
    except Exception:
        return None


# ===================================================================
#  TXT
# ===================================================================

_FIG_CAP_RE = re.compile(r"^\s*(?:Figure|Fig\.|Slika)\s*\d+(?:[.\-–]\d+)*", re.I)


def _vector_figures(page, skip: list) -> list:
    """Drawn (vector) figures – diagrams made of lines and boxes, not pictures. Accepted only next to a
    "Figure N.N" caption, so tables (also drawn) are not taken. Returns [(rect, caption)]."""
    try:
        caps = []
        for b in page.get_text("blocks"):
            if len(b) >= 5 and _FIG_CAP_RE.match(b[4] or ""):
                caps.append((fitz.Rect(b[:4]), re.sub(r"\s+", " ", b[4]).strip()[:200]))
        if not caps:
            return []
        rects = [fitz.Rect(d["rect"]) + (-0.5, -0.5, 0.5, 0.5) for d in page.get_drawings() if d.get("rect") is not None]
        rects = [r for r in rects if r.is_valid and not r.is_infinite and r.width < page.rect.width * 0.98]   # lines have 0 width
        if len(rects) < 6:
            return []
        # merge drawings that touch or lie within 14 pt of each other
        rects.sort(key=lambda r: (r.y0, r.x0))
        groups: list = []
        for r in rects:
            near = r + (-14, -14, 14, 14)
            for g in groups:
                if g["box"].intersects(near):
                    g["box"] |= r
                    g["n"] += 1
                    break
            else:
                groups.append({"box": fitz.Rect(r), "n": 1})
        changed = True
        while changed:                                     # groups that grew into each other
            changed = False
            for i in range(len(groups)):
                for j in range(len(groups) - 1, i, -1):
                    if (groups[i]["box"] + (-14, -14, 14, 14)).intersects(groups[j]["box"]):
                        groups[i]["box"] |= groups[j]["box"]
                        groups[i]["n"] += groups[j]["n"]
                        del groups[j]
                        changed = True
        out = []
        for cap_rect, cap in caps:
            best = None
            for g in groups:
                b = g["box"]
                if g["n"] < 4 or b.width < 110 or b.height < 50 or any(abs(b & s) > 0.5 * abs(b) for s in skip):
                    continue
                gap = cap_rect.y0 - b.y1 if cap_rect.y0 >= b.y1 - 4 else b.y0 - cap_rect.y1    # caption under or above
                if -4 <= gap <= 60 and (b.x0 < cap_rect.x1 and cap_rect.x0 < b.x1):
                    if best is None or gap < best[0]:
                        best = (gap, b)
            if best:
                out.append(((best[1] + (-10, -10, 10, 10)) & page.rect, cap))
        return out
    except Exception:
        return []


def _figure_md(name: str, folder: str, caption: str) -> str:
    """Figure link + caption; the caption line is what search and the encyclopedia see."""
    cap = re.sub(r"\s+", " ", caption.replace("[", "(").replace("]", ")")).strip()
    return f"\n\n![{cap}](<{folder}/{name}>)\n*{cap}*\n"


def _looks_like_code(txt: str) -> bool:
    """OCR text of a screenshot: code/terminal (keep as text) or a diagram (keep as image)?"""
    lines = [l for l in txt.splitlines() if l.strip()]
    if len(lines) < 2:
        return False
    codeish = sum(bool(re.search(r"[=(){}\[\]:;$#>]|^\s{2,}|\b(def|class|import|return|print|sudo|cd|ls|echo|for|if)\b", l))
                  for l in lines)
    return codeish / len(lines) >= 0.4


def _read_text_any(src: Path) -> str:
    raw = src.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1250", "latin-1"):
        try:
            if enc == "utf-16" and raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def _convert_html(src: Path, dst: Path, res: ConversionResult) -> None:
    """Saved web page / documentation page -> Markdown (menus, ads and scripts removed, code blocks kept)."""
    if BeautifulSoup is None or html2md is None:
        raise RuntimeError("beautifulsoup4 / markdownify missing")
    soup = BeautifulSoup(_read_text_any(src), "html.parser")
    title = (soup.title.get_text(" ", strip=True) if soup.title else "") or src.stem
    for tag in soup(["style", "script", "noscript", "nav", "header", "footer", "aside", "form", "iframe", "svg", "button"]):
        tag.decompose()
    for tag in soup.find_all(attrs={"class": re.compile(r"(^|[-_ ])(nav|menu|sidebar|footer|header|cookie|banner|advert|ads|share|social|breadcrumb|toc)([-_ ]|$)", re.I)}):
        tag.decompose()
    main = soup.find("main") or soup.find("article") or soup.find(attrs={"role": "main"}) or soup.body or soup
    blocks = []
    for pre in main.find_all("pre"):                       # code is taken out before markdownify (keeps indentation)
        cls = " ".join(pre.get("class", []) + (pre.code.get("class", []) if pre.code else []))
        m = re.search(r"(?:language|lang|highlight)-(\w+)", cls)
        blocks.append(f"```{m.group(1) if m else ''}\n{pre.get_text().strip(chr(10)).rstrip()}\n```")
        p = soup.new_tag("p")
        p.string = f"CODEBLOCK{len(blocks) - 1}X"
        pre.replace_with(p)
    for img in main.find_all("img"):
        img.decompose()                                    # web images are mostly decoration; links would be broken
    text = html2md(str(main), heading_style="ATX", bullets="-")
    text = re.sub(r"CODEBLOCK(\d+)X", lambda m: blocks[int(m.group(1))], text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(f"# {title}\n\n_Source: {src.name} · converted {datetime.now():%Y-%m-%d}_\n\n{text}\n", encoding="utf-8")
    res.pages = res.text_pages = 1


def _convert_code(src: Path, dst: Path, res: ConversionResult) -> None:
    """A .py / .sh file -> Markdown: the leading docstring/comment as text, the code in one block.
    So scripts become searchable "code sources" next to the books."""
    lang = CODE_SOURCES[src.suffix.lower()]
    code = _read_text_any(src).replace("\r\n", "\n").rstrip()
    intro = ""
    if lang == "python":
        m = re.match(r'\s*(?:#![^\n]*\n)?(?:#[^\n]*coding[^\n]*\n)?\s*(?:[rRuU]?("""|\'\'\'))(.*?)\1', code, re.S)
        if m:
            intro = m.group(2).strip()
    if not intro:                                          # leading comment block (also for bash)
        lines = []
        for ln in code.splitlines():
            if ln.startswith("#!") or (not lines and not ln.strip()):
                continue
            if ln.lstrip().startswith("#"):
                lines.append(ln.lstrip()[1:].strip())
            else:
                break
        intro = "\n".join(lines).strip()
    funcs = re.findall(r"^\s*(?:def|class)\s+(\w+)|^\s*(?:function\s+)?(\w+)\s*\(\)\s*\{", code, re.M)
    names = [a or b for a, b in funcs][:40]
    body = [f"# {src.name}", "", f"_Code source: {src.name} · {len(code.splitlines())} lines · converted {datetime.now():%Y-%m-%d}_", ""]
    if intro:
        body += [intro, ""]
    if names:
        body += ["Defines: " + ", ".join(f"`{n}`" for n in names), ""]
    body += [f"```{lang}", code, "```", ""]
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(body), encoding="utf-8")
    res.pages = res.text_pages = 1


def _convert_ipynb(src: Path, dst: Path, res: ConversionResult) -> None:
    """Jupyter notebook -> Markdown cells as text, code cells as ```python blocks (outputs dropped)."""
    nb = json.loads(_read_text_any(src))
    body = [f"# {src.stem}", "", f"_Notebook: {src.name} · converted {datetime.now():%Y-%m-%d}_", ""]
    for cell in nb.get("cells", []):
        txt = "".join(cell.get("source", [])).strip()
        if not txt:
            continue
        body += [f"```python\n{txt}\n```" if cell.get("cell_type") == "code" else txt, ""]
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(body), encoding="utf-8")
    res.pages = res.text_pages = 1


def _convert_txt(src: Path, dst: Path, res: ConversionResult) -> None:
    raw = src.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1250", "latin-1"):
        try:
            text = raw.decode(enc)
            if enc == "utf-16" and not raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            break
        except Exception:
            continue
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(f"# {src.stem}\n\n_Source: {src.name}_\n\n{text.strip()}\n", encoding="utf-8")
    res.pages = res.text_pages = 1


# ===================================================================
#  LOCAL-RAG (mcp-local-rag) – adding new .md to RAG_DB
# ===================================================================

def _find_npx() -> Optional[str]:
    if RAG_NPX:
        return RAG_NPX if Path(RAG_NPX).exists() else None
    found = shutil.which("npx")
    if found:
        return found
    home = Path.home()
    cands = [Path(r"C:\Program Files\nodejs\npx.cmd"), home / "nodejs" / "npx.cmd",
             home / "AppData/Roaming/npm/npx.cmd", SCRIPT_DIR / "nodejs" / "npx.cmd", ROOT_DIR / "nodejs" / "npx.cmd"]
    for root in (home / "nodejs", SCRIPT_DIR / "nodejs", ROOT_DIR / "nodejs"):          # unpacked ZIP: nodejs/node-v24.x-win-x64/npx.cmd
        with contextlib.suppress(Exception):
            cands += sorted(root.glob("node-v*/npx.cmd"), reverse=True)
    for cand in cands:
        if cand.exists():
            return str(cand)
    return None


def _rag_cmd(*sub: str) -> Optional[List[str]]:
    npx = _find_npx()
    if not npx:
        return None
    cmd = [npx, "-y", "mcp-local-rag@0.23.5", "--db-path", str(RAG_DB_PATH), "--cache-dir", str(RAG_CACHE_DIR)]
    if RAG_MODEL_NAME:
        cmd += ["--model-name", RAG_MODEL_NAME]
    return cmd + list(sub)


def _rag_run(*sub: str, timeout: int = 3600):
    cmd = _rag_cmd(*sub)
    if cmd is None:
        raise RuntimeError("npx not found (install Node.js)")
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = dict(os.environ)
    env["PATH"] = str(Path(cmd[0]).parent) + os.pathsep + env.get("PATH", "")   # portable Node (ZIP) without installation
    if RAG_MODEL_NAME:
        env["MODEL_NAME"] = RAG_MODEL_NAME
    env["RAG_DTYPE"] = RAG_DTYPE
    return subprocess.run(cmd, cwd=str(OUTPUT_DIR), env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, stdin=subprocess.DEVNULL, **kw)


def _rag_ready() -> str:
    """'' if everything is ready, otherwise the reason."""
    if not RAG_AUTO_INGEST:
        return "RAG_AUTO_INGEST=0"
    if not RAG_DB_PATH.exists():
        return f"RAG database does not exist: {RAG_DB_PATH} (not creating a new one)"
    if not _find_npx():
        return "npx not found – install Node.js (GUIDE 2.3) or set RAG_NPX"
    mf = RAG_DB_PATH / "_model.json"
    if mf.exists():
        with contextlib.suppress(Exception):
            m = json.loads(mf.read_text(encoding="utf-8"))
            if m.get("MODEL_NAME") != RAG_MODEL_NAME or m.get("RAG_DTYPE", "fp32") != RAG_DTYPE:
                return (f"The RAG database was built with the model {m.get('MODEL_NAME')} ({m.get('RAG_DTYPE')}), but the setting is "
                        f"{RAG_MODEL_NAME} ({RAG_DTYPE}) – not mixing models (set RAG_MODEL_NAME / RAG_DTYPE)")
    return ""


def rag_ingest(md: Path) -> str:
    """Adds one .md to the Local-Rag database. Existing chunks of THAT file are replaced, nothing else is touched."""
    why = _rag_ready()
    if why:
        return why
    for attempt in range(4):                       # conflict with another writer (e.g. Local-Rag in Jan) -> retry
        try:
            r = _rag_run("ingest", "--base-dir", str(OUTPUT_DIR), str(md))
        except subprocess.TimeoutExpired:
            return "timeout"
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}"
        out_ = (r.stdout or "") + (r.stderr or "")
        if re.search(r"Retryable|commit conflict|preempted", out_) and attempt < 3:
            time.sleep(10 * (attempt + 1))
            continue
        break
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    if r.returncode != 0 or re.search(r"Failed:\s*[1-9]", out):
        tail = [ln for ln in out.strip().splitlines() if ln.strip() and "npm " not in ln][-3:]
        return "error: " + " | ".join(tail)[:300]
    if "SKIPPED" in out or re.search(r"Total chunks:\s*0\b", out):
        return "skipped (0 chunks – file nearly empty)"
    return "ok"


def rag_missing() -> List[Path]:
    """.md files in Documents that are not in the RAG database yet (via 'mcp-local-rag list')."""
    why = _rag_ready()
    if why:
        raise RuntimeError(why)
    r = _rag_run("list", "--base-dir", str(OUTPUT_DIR), timeout=900)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "")[-300:])
    out = r.stdout
    data = json.loads(out[out.index("{"):])
    return [Path(f["filePath"]) for f in data.get("files", [])
            if not f.get("ingested") and f["filePath"].lower().endswith(".md")
            and not Path(f["filePath"]).name.startswith("_")]


MIN_FREE_GB = float(os.environ.get("MIN_FREE_GB", "8"))


def disk_free_gb() -> float:
    with contextlib.suppress(Exception):
        return shutil.disk_usage(OUTPUT_DIR if OUTPUT_DIR.exists() else ROOT_DIR).free / 1e9
    return 999.0


def disk_problem(extra: str = "") -> str:
    """'' if all is fine, otherwise why we must stop (too little space, or RAG reported a full disk)."""
    if re.search(r"not enough space|No space left|os error 112|os error 28", extra or "", re.I):
        return "The RAG database reports the DISK IS FULL – stopping so no books are skipped. Free up space and run again (it continues)."
    free = disk_free_gb()
    if free < MIN_FREE_GB:
        return f"Only {free:.1f} GB free on the disk (minimum {MIN_FREE_GB:.0f} GB) – stopping. Free up space and run again (it continues)."
    return ""


def rag_ingest_missing(progress=None) -> str:
    missing = rag_missing()
    ok, bad = 0, []
    for n, md in enumerate(missing, 1):
        if disk_problem():
            bad.append(disk_problem())
            break
        if progress:
            progress(f"RAG {n}/{len(missing)}: {md.name}")
        r = rag_ingest(md)
        _append_run_log(f"RAG  {r:<4} {md}")
        if r == "ok":
            ok += 1
        else:
            bad.append(f"{md.name}: {r}")
    lines = [f"🗂  RAG: added {ok} od {len(missing)} missing files to {RAG_DB_PATH}"]
    lines += [f"  ❌ {b}" for b in bad[:30]]
    return "\n".join(lines)


# ===================================================================
#  .md CLEANUP (clean_md.py): code into blocks, headers out, broken code -> Qwen
# ===================================================================

_CLEAN_LLM_OK: Optional[bool] = None


def _text_model() -> str:
    if JAN_MODEL:
        return JAN_MODEL
    base = JAN_API_URL.split("/chat/completions")[0]
    ids = [m.get("id", "") for m in JanVision._http("GET", f"{base}/models", timeout=8).get("data", [])]
    return next((i for i in ids if "qwen" in i.lower()), ids[0] if ids else "")


def _llm_text(system: str, user: str) -> str:
    payload = {"model": _text_model(), "temperature": 0, "max_tokens": 4000,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
               **config.no_think()}
    data = JanVision._http("POST", JAN_API_URL, payload, timeout=300)
    return re.sub(r"<think>.*?</think>", "", data["choices"][0]["message"]["content"] or "", flags=re.S).strip()


def _clean_llm():
    """Returns the model function or None (checks the server once per run)."""
    global _CLEAN_LLM_OK
    if CLEAN_LLM == "0":
        return None
    if _CLEAN_LLM_OK is None:
        try:
            _CLEAN_LLM_OK = bool(_llm_text("Reply briefly.", "Reply with OK"))
        except Exception as exc:
            _CLEAN_LLM_OK = False
            logger.warning("Code cleanup without the model (%s: %s)", type(exc).__name__, exc)
    return _llm_text if _CLEAN_LLM_OK else None


def _rag_forget(path: Path) -> None:
    """The text of a file changed: remove it from RAG_DB\\_progress.json so build_rag_db.py ingests it again."""
    with contextlib.suppress(Exception):
        pf = RAG_DB_PATH / "_progress.json"
        done = json.loads(pf.read_text(encoding="utf-8"))
        rel = str(path.relative_to(OUTPUT_DIR))
        if done.pop(rel, None) is not None:
            pf.write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")


def clean_file(path: Path, use_llm: bool = True, force: bool = False, progress=None) -> str:
    """Cleans one .md in place. Returns short statistics."""
    if clean_md is None:
        return "clean_md.py not found"
    text = path.read_text(encoding="utf-8", errors="replace")
    head = text[:600]
    if not force and clean_md.is_cleaned(head, clean_md.VERSION):
        # light patch for books already cleaned: character-level fixes only (no full re-clean, no LLM)
        fixed, lst = clean_md.light_fixes(text)
        if fixed != text:
            text = fixed
            path.write_text(text, encoding="utf-8")
            _rag_forget(path)
            if not (use_llm and ("no-llm" in head or "bez-llm" in head)):
                return "text fixes: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in lst.items())
    old_version = clean_md.is_cleaned(head) and not clean_md.is_cleaned(head, clean_md.VERSION)
    if force or old_version:
        orig = _original_from_archive(path)          # best: start from the original in the ZIP
        if orig is not None:
            text = orig
        text = re.sub(r"<!-- (?:cleaned|sredjeno):[^>]*-->\n?", "", text, count=1)
        text = re.sub(r"<!-- (?:code-not-fixed|kod-nepopravljen):[^>]*-->\n?", "", text)
    only_code = clean_md.MARKER_NO_LLM in text[:600] or f"sredjeno: {clean_md.VERSION} bez-llm" in text[:600]
    if only_code:
        st = {}
        new = text
    else:
        new, st = clean_md.clean_markdown(text)
        if progress:
            progress(f"text cleaned, code blocks +{st.get('new_code_blocks', 0)}; now the code")
        if st.get("already_cleaned"):
            return "already cleaned"
    llm = _clean_llm() if use_llm else None
    if only_code and llm is None:
        return "waiting for Qwen (no-llm)"
    rejects: list = []
    new, st2 = clean_md.fix_code_blocks(new, llm=llm, parallel=CLEAN_PARALLEL, do_pep8=CLEAN_PEP8, progress=progress,
                                        report=rejects, mark=CLEAN_MARKERS)
    _save_rejects(path, rejects)
    todo_left = st2.get("broken", 0) + st2.get("fragments_for_pep8", 0)
    marker = clean_md.MARKER_NO_LLM if (llm is None and todo_left) else clean_md.MARKER
    new = re.sub(r"<!-- (?:cleaned|sredjeno):[^>]*-->", marker, new, count=1)
    path.write_text(new, encoding="utf-8")
    return (f"code blocks +{st.get('new_code_blocks', 0)}, headers -{st.get('headers', 0) + st.get('watermarks', 0)}, "
            f"broken code {st2.get('broken', 0)} + fragments {st2.get('fragments_for_pep8', 0)} -> Qwen fixed "
            f"{sum(v for k, v in st2.items() if k.startswith('fixed'))} "
            f"(2nd attempt {st2.get('fixed_2nd_attempt', 0)}, text moved out {st2.get('fixed_text_moved_out', 0)}, "
            f"OCR char {st2.get('fixed_small_ocr_edits', 0)}), "
            f"left as is {st2.get('rejected_code_changed', 0) + st2.get('rejected_does_not_parse', 0)}"
            + ("" if llm else " (no model – will be completed later)") + f", pep8 {st2.get('pep8', 0)}")


ARCHIVE = OUTPUT_DIR / "_original_md.zip"
REPORTS_DIR = _dir("Reports", "_reports") if (ROOT_DIR / "Reports").exists() or (ROOT_DIR / "_reports").exists() else _dir("Reports", "_izvestaji")                      # outside Documents -> not in RAG
REJECTED_JSONL = REPORTS_DIR / "rejected_code.jsonl"


def _save_rejects(path: Path, rows: list) -> None:
    if not rows:
        return
    with contextlib.suppress(Exception):
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            book = str(path.resolve().relative_to(OUTPUT_DIR.resolve()))
        except ValueError:
            book = path.name
        with REJECTED_JSONL.open("a", encoding="utf-8") as f:
            for r in rows[:300]:
                f.write(json.dumps({"book": book, "date": datetime.now().isoformat(timespec="seconds"), **r},
                                   ensure_ascii=False) + "\n")


def rejects_report() -> str:
    """Overview of rejected blocks by reason + examples -> _reports/rejected_code_report.md"""
    if not REJECTED_JSONL.exists():
        return f"No report ({REJECTED_JSONL}). It is created during cleanup with Qwen."
    rows = []
    with REJECTED_JSONL.open(encoding="utf-8") as f:
        for ln in f:
            with contextlib.suppress(Exception):
                rows.append(json.loads(ln))
    from collections import Counter as _C
    by_reason = _C(f"{r.get('kind')} / {r.get('reason')}" for r in rows)
    norm = lambda g: re.sub(r" (on line|at line) \d+\)?", "", re.sub(r" \(red.*", "", g or ""))
    by_err = _C(norm(r.get("error", "")) for r in rows)
    by_book = _C(r.get("book") for r in rows)
    L = [f"# Rejected code – overview ({len(rows)} blocks from {len(by_book)} books)", "",
         "## By reason", *[f"- {c}× {k}" for k, c in by_reason.most_common()], "",
         "## By error (Python)", *[f"- {c}× {k}" for k, c in by_err.most_common(25)], "",
         "## By book", *[f"- {c}× {k}" for k, c in by_book.most_common(20)], "", "## Examples"]
    shown = _C()
    for r in rows:
        key = norm(r.get("error", ""))
        if shown[key] >= 4:
            continue
        shown[key] += 1
        L += ["", f"### {r.get('book')} · line {r.get('line')} · {r.get('kind')} / {r.get('reason')}",
              f"Error: `{r.get('error')}`", "", "Original:", "```python", r.get("code", "")[:1200], "```"]
        if r.get("attempt1"):
            L += ["Qwen attempt 1:", "```python", r["attempt1"][:1200], "```"]
        if r.get("attempt2_levels"):
            L += [f"Qwen attempt 2 (levels): `{r['attempt2_levels'][:200]}`"]
    out = REPORTS_DIR / "rejected_code_report.md"
    out.write_text("\n".join(L), encoding="utf-8")
    return "\n".join(L[:40 + len(by_reason)]) + f"\n…\n📄 Full report with examples: {out}"


def _arc_name(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(OUTPUT_DIR.resolve())).replace("\\", "/")
    except ValueError:
        return "_outside_documents/" + path.name


def _original_from_archive(path: Path) -> Optional[str]:
    with contextlib.suppress(Exception):
        with zipfile.ZipFile(ARCHIVE) as z:
            return z.read(_arc_name(path)).decode("utf-8", errors="replace")
    return None


def _archive_original(path: Path) -> None:
    """Before the first cleanup the original goes into the ZIP (compressed, little space)."""
    try:
        arc = str(path.resolve().relative_to(OUTPUT_DIR.resolve())).replace("\\", "/")
    except ValueError:
        arc = "_outside_documents/" + path.name
    with zipfile.ZipFile(ARCHIVE, "a", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        if arc not in z.namelist():
            z.write(path, arc)


def clean_existing(domain: str = "", limit: int = 0, use_llm: bool = True, force: bool = False,
                    progress=None, echo=None) -> str:
    """Cleans existing .md in Documents (skips cleaned ones), keeps originals in the ZIP and re-adds them to RAG."""
    if clean_md is None:
        return "❌ clean_md.py not found next to the script"
    root = OUTPUT_DIR / domain if domain else OUTPUT_DIR
    # only books: generated output (_Knowledge, _Destileria, …) lives in folders starting with "_"
    files = sorted(p for p in root.rglob("*.md")
                   if not any(x.startswith("_") for x in p.relative_to(OUTPUT_DIR).parts))
    todo = []
    say = echo or (lambda m: print(m, flush=True))
    say(f"🔎 checking {len(files)} books for what needs cleaning (1–3 min) …")
    for i, p in enumerate(files, 1):
        if i % 100 == 0:
            say(f"   {i}/{len(files)} checked · {len(todo)} need work")
        with contextlib.suppress(Exception):
            with p.open(encoding="utf-8", errors="replace") as f:
                head = f.read(600)
            if (force or not clean_md.is_cleaned(head) or (use_llm and ("no-llm" in head[:600] or "bez-llm" in head[:600]))
                    or not clean_md.is_cleaned(head, clean_md.VERSION)):
                todo.append(p)
            else:                                    # cleaned with the current rules: only if a light fix applies
                t = p.read_text(encoding="utf-8", errors="replace")
                if clean_md.light_fixes(t)[0] != t:
                    todo.append(p)
    if limit:
        todo = todo[:limit]
    if not todo:
        return f"✅ All .md in {root} are already cleaned ({len(files)})."
    ok = bad = 0
    rag_ok = 0
    t0 = time.time()
    for n, p in enumerate(todo, 1):
        why = disk_problem()
        if why:
            if echo:
                echo(f"🛑 {why}")
            break
        msg = f"[{n}/{len(todo)}] {p.relative_to(OUTPUT_DIR)}"
        if echo:
            echo(msg)
        if progress:
            progress(msg)
        try:
            _archive_original(p)
            st = clean_file(p, use_llm=use_llm, force=force,
                            progress=(lambda d, m=msg: progress(f"{m} – {d}")) if progress else None)
            r = rag_ingest(p) if RAG_AUTO_INGEST else "-"
            rag_ok += r == "ok"
            _append_run_log(f"CLEAN OK   {p.relative_to(OUTPUT_DIR)}  ({st}, RAG {r})")
            if echo:
                echo(f"      ✅ {st} · RAG {r}")
            ok += 1
            why = disk_problem(str(r))
            if why:
                if echo:
                    echo(f"🛑 {why}")
                break
        except Exception as exc:
            bad += 1
            _append_run_log(f"CLEAN FAIL {p.relative_to(OUTPUT_DIR)}  {type(exc).__name__}: {exc}")
            if echo:
                echo(f"      ❌ {type(exc).__name__}: {exc}")
    return (f"🧹 Cleaned: {ok} · error: {bad} · re-added to RAG: {rag_ok} · {(time.time() - t0) / 60:.0f} min\n"
            f"   Originals: {ARCHIVE}")


# ===================================================================
#  DUPLICATE BOOKS (same content / other edition) – by content, not by name
# ===================================================================
DUPLICATES_DIR = _dir("_duplicates", "_duplikati")          # outside Documents -> outside RAG; nothing is deleted
DUP_PLAN = REPORTS_DIR / "duplicates_plan.json"


def _book_sketch(p: Path, k: int = 1500) -> Tuple[List[int], int]:
    import zlib
    import heapq
    text = p.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"```.*?```", " ", text, flags=re.S)           # compare text, not code (code repeats everywhere)
    words = re.findall(r"[a-z]{3,}", text.lower())
    hs = {zlib.crc32(" ".join(words[i:i + 7]).encode()) for i in range(0, max(0, len(words) - 7), 2)}
    return heapq.nsmallest(k, hs), len(words)


_TITLE_NOISE = {"by", "the", "a", "an", "of", "and", "to", "for", "with", "in", "on", "your", "edition", "ed", "nd",
                "rd", "th", "st", "pdf", "pdfdrive", "z", "lib", "org", "sk", "lib", "epub", "nbsped", "com", "www",
                "ebook", "book", "books", "guide", "introduction", "python", "programming", "packt", "publishing",
                "oreilly", "media", "press", "inc", "un", "ru", "https", "coderbooks", "rulit", "me", "obooko"}


def _title_tokens(p: Path) -> set:
    toks = re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", p.stem).lower())
    return {t for t in toks if len(t) > 2 and t not in _TITLE_NOISE}


def _title_overlap(a: Path, b: Path) -> float:
    ta, tb = _title_tokens(a), _title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def _book_rank(p: Path, words: int) -> tuple:
    """Which copy is best: Python 3 code, newer edition/year, no MEAP/ru/(1), less OCR, larger."""
    name = re.sub(r"[._]", " ", p.stem.lower())
    ed = max([int(x) for x in re.findall(r"(\d{1,2})\s*(?:st|nd|rd|th|e)?\s*(?:ed\b|edition)", name)] or [0])
    year = max([int(x) for x in re.findall(r"(?<!\d)(?:19[89]\d|20[0-3]\d)(?!\d)", name)] or [0])
    bad = 1 if re.search(r"\(ru\)|\bru\b|meap|early release|raw & unedited|\(\d\)", name) else 0
    ocr_ratio, py3 = 0.0, 0.5
    with contextlib.suppress(Exception):
        t = p.read_text(encoding="utf-8", errors="replace")
        pages = max(1, t.count("<!-- page") + t.count("--- PAGE"))
        ocr_ratio = t.count("(OCR)") / pages
        p3 = len(re.findall(r"\bprint\(", t))
        p2 = len(re.findall(r"^\s*(>>> )?print [\"'a-z]", t, re.M))
        py3 = p3 / max(1, p3 + p2)
    return (round(py3, 1) >= 0.7, -bad, max(year, 0), ed, -round(ocr_ratio, 1), words)


def dup_scan(domain: str = "") -> str:
    """Finds duplicates and old editions by CONTENT. Report + plan only; moves nothing."""
    root = OUTPUT_DIR / domain if domain else OUTPUT_DIR
    files = sorted(p for p in root.rglob("*.md") if "_Knowledge" not in p.parts and not p.name.startswith("_"))
    sk: Dict[Path, set] = {}
    wc: Dict[Path, int] = {}
    for n, p in enumerate(files, 1):
        if n % 10 == 0 or n == len(files):
            _status_line(f"[{n}/{len(files)}] reading {p.relative_to(OUTPUT_DIR)}")
        with contextlib.suppress(Exception):
            h, w = _book_sketch(p)
            if w > 3000:
                sk[p], wc[p] = set(h), w
    inv: Dict[int, list] = {}
    for p, hs in sk.items():
        for h in hs:
            inv.setdefault(h, []).append(p)
    pair: Dict[tuple, int] = {}
    for h, ps in inv.items():
        if 1 < len(ps) <= 30:
            for i in range(len(ps)):
                for j in range(i + 1, len(ps)):
                    key = (ps[i], ps[j])
                    pair[key] = pair.get(key, 0) + 1
    parent = {p: p for p in sk}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    sims = {}
    to_check = []
    for (a, b), c in pair.items():
        sim = c / min(len(sk[a]), len(sk[b]))           # ~ share of the smaller book contained in the larger one
        if sim >= 0.35:
            sims[(a, b)] = sim
            # sure: almost the same content, OR similar enough content + same title (other edition / other conversion)
            if sim >= 0.7 or _title_overlap(a, b) >= 0.5:
                parent[find(a)] = find(b)
            else:
                to_check.append((sim, a, b))
    groups: Dict[Path, list] = {}
    for p in sk:
        groups.setdefault(find(p), []).append(p)
    groups_l = [g for g in groups.values() if len(g) > 1]
    print(file=sys.stderr)
    plan, L = [], [f"📚 Checked {len(sk)} books{' in ' + domain if domain else ' in all domains'} · duplicate/edition groups: {len(groups_l)} · to check manually: {len(to_check)}", ""]
    for g in sorted(groups_l, key=lambda g: -len(g)):
        g = sorted(g, key=lambda p: _book_rank(p, wc[p]), reverse=True)
        keep, rest = g[0], g[1:]
        L.append(f"✅ KEEP: {keep.relative_to(OUTPUT_DIR)}")
        for r in rest:
            sim = max(sims.get((r, keep), 0), sims.get((keep, r), 0),
                      max([sims.get((r, x), sims.get((x, r), 0)) for x in g if x != r] or [0]))
            kind = "duplicate" if sim >= 0.7 else "other edition / partly the same"
            other = "" if r.parent == keep.parent else f"  ⚠ the kept copy is in ANOTHER folder: {keep.parent.relative_to(OUTPUT_DIR)}"
            L.append(f"   ↳ remove ({kind}, similarity {sim:.0%}): {r.relative_to(OUTPUT_DIR)}{other}")
            plan.append({"drop": _dup_rel(r), "keep": _dup_rel(keep), "similarity": round(sim, 2), "kind": kind})
        L.append("")
    linked = {p for g in groups_l for p in g}
    pr = [(sim, a, b) for sim, a, b in sorted(to_check, reverse=True)]
    if pr:
        L.append("⚠️  CHECK MANUALLY – similar content, different titles (NOT in the plan, nothing is removed):")
        for sim, a, b in pr[:60]:
            L.append(f"   {sim:.0%}  {a.relative_to(OUTPUT_DIR)}  ↔  {b.relative_to(OUTPUT_DIR)}")
        L.append("   (if a pair really is the same book, add it in the panel review or just move the file)")
        L.append("")
    _ = linked
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    for it in plan:                                      # plan from the automatic search: waits for review in the panel
        it.setdefault("approved", it.get("kind") == "duplicate")
    DUP_PLAN.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    (REPORTS_DIR / "duplicates_check.json").write_text(json.dumps(
        [{"a": _dup_rel(a), "b": _dup_rel(b), "similarity": round(sim, 2)} for sim, a, b in pr[:200]],
        ensure_ascii=False, indent=1), encoding="utf-8")
    (REPORTS_DIR / "duplicates_report.txt").write_text("\n".join(L), encoding="utf-8")
    L.append(f"📄 Plan: {DUP_PLAN}  (review it in the panel: “Review duplicates side by side”)")
    L.append("▶ Apply: --duplicates-apply  (moves approved copies to _duplicates\\ and removes them from RAG; undo: move the file back and --rag-ingest-missing)")
    return "\n".join(L)


def _dup_rel(p) -> str:
    """Path in the plan relative to Documents (works on Windows and when the plan was made elsewhere)."""
    try:
        return Path(p).resolve().relative_to(OUTPUT_DIR.resolve()).as_posix()
    except Exception:
        return str(p)


def _dup_abs(p: str) -> Path:
    q = Path(p)
    if q.is_absolute() and q.exists():
        return q
    s = str(p).replace("\\", "/")
    for marker in ("/Documents/", "/Dokumenti/"):     # absolute path from another computer
        if marker in s:
            s = s.split(marker, 1)[1]
            break
    return OUTPUT_DIR / Path(*s.split("/"))


def dup_apply() -> str:
    if not DUP_PLAN.exists():
        return "No plan – run --duplicates first"
    plan = json.loads(DUP_PLAN.read_text(encoding="utf-8"))
    moved = rag_del = 0
    skipped = 0
    for it in plan:
        if it.get("approved") is False:                  # not approved in the panel
            skipped += 1
            continue
        src = _dup_abs(it["drop"])
        if not src.exists():
            continue
        dst = DUPLICATES_DIR / _arc_name(src)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not _rag_ready():
            with contextlib.suppress(Exception):
                r = _rag_run("delete", str(src), timeout=600)
                rag_del += r.returncode == 0
        shutil.move(str(src), str(dst))
        moved += 1
        _append_run_log(f"DUPLICATE  {src.name} -> {dst}  (kept: {_dup_abs(it['keep']).name})")
        print(f"  ↳ {src.relative_to(OUTPUT_DIR) if src.is_relative_to(OUTPUT_DIR) else src.name}  →  _duplicates   "
              f"(stays: {_dup_abs(it['keep']).relative_to(OUTPUT_DIR) if _dup_abs(it['keep']).is_relative_to(OUTPUT_DIR) else it['keep']})", flush=True)
    return (f"📦 Moved to {DUPLICATES_DIR}: {moved} · removed from RAG: {rag_del}"
            + (f" · not approved (stays in Documents): {skipped}" if skipped else ""))


# ===================================================================
#  ORCHESTRATOR
# ===================================================================

class BookConverter:
    def __init__(self, use_vision: bool = True):
        self.ocr = _tesseract_ok() and fitz is not None and Image is not None
        if not self.ocr:
            logger.warning("Tesseract not available (%s) – OCR is skipped.", TESSERACT_CMD)
        self._vision: Optional[JanVision] = None
        self._use_vision = use_vision

    @property
    def vision(self) -> Optional[JanVision]:
        if self._vision is None and self._use_vision:
            self._vision = JanVision()
            if self._vision.enabled:
                logger.info("Vision: Jan model '%s'", self._vision.model)
            else:
                logger.info("Vision off: %s", self._vision.reason)
        return self._vision

    def plan(self, force: bool = False):
        """Returns a list of (src, category, dst, already_done_path)."""
        idx = {} if force else _existing_md_index()
        out = []
        for src in _list_input_files():
            cat = _detect_category(src)
            dst = _output_path(src, cat)
            if src.suffix.lower() in _EXACT_NAME_SOURCES:
                done = None if force else (dst if dst.exists() else None)
            else:
                done = None if force else (dst if dst.exists() else idx.get(_norm(src.stem)))
            out.append((src, cat, dst, done))
        return out

    def convert_one(self, src: Path, category: str, dst: Path, progress=None) -> ConversionResult:
        res = ConversionResult(filename=str(src.relative_to(INPUT_DIR)) if src.is_relative_to(INPUT_DIR) else src.name,
                               output_path=str(dst), format=src.suffix.lower().lstrip("."), category=category)
        t0 = time.time()
        tmp = dst.with_suffix(".md.part")
        try:
            if fitz is None and res.format == "pdf":
                raise RuntimeError("PyMuPDF is not installed (pip install pymupdf)")
            if category == "fitness":
                _db_forget_book(src.name)
            if res.format == "pdf":
                vision = self.vision if category == "fitness" else None
                done = False
                if PDF_ENGINE == "docling" and category != "fitness":
                    try:
                        DoclingConverter().convert(src, tmp, category, res, progress)
                        done = True
                    except Exception as exc:          # not installed, out of memory … -> the standard engine
                        logger.warning("Docling failed for %s (%s: %s) – standard engine instead",
                                       src.name, type(exc).__name__, str(exc)[:200])
                        if progress:
                            progress(f"Docling failed ({type(exc).__name__}) – standard engine")
                        res.text_pages = res.ocr_pages = 0
                if not done:
                    PDFConverter(self.ocr, vision).convert(src, tmp, category, res, progress)
            elif res.format == "epub":
                vision = self.vision if category == "fitness" else None
                EPUBConverter(self.ocr, vision).convert(src, tmp, category, res, progress)
            elif res.format in ("html", "htm"):
                _convert_html(src, tmp, res)
            elif "." + res.format in CODE_SOURCES:
                _convert_code(src, tmp, res)
            elif res.format == "ipynb":
                _convert_ipynb(src, tmp, res)
            else:
                _convert_txt(src, tmp, res)
            if CLEAN and clean_md is not None:
                if progress:
                    progress("cleaning code and structure")
                res.cleaned = clean_file(tmp, progress=progress)
            # .part -> .md only when everything is done (no half files in RAG)
            tmp.replace(dst)
            res.success = True
            if RAG_AUTO_INGEST:
                if progress:
                    progress("adding to the RAG database")
                res.rag = rag_ingest(dst)
                if res.rag != "ok":
                    logger.warning("RAG ingest %s: %s", dst.name, res.rag)
        except Exception as exc:
            res.error = f"{type(exc).__name__}: {exc}"
            logger.error("❌ %s: %s", src.name, res.error)
            logger.debug(traceback.format_exc())
            with contextlib.suppress(Exception):
                if tmp.exists():
                    tmp.unlink()
        res.duration_sec = round(time.time() - t0, 1)
        _append_run_log(
            f"{'OK  ' if res.success else 'FAIL'} [{category}] {res.filename} -> {dst}  "
            f"({res.pages} pages, OCR {res.ocr_pages}, screenshot-OCR {res.screenshot_ocr}, images {res.images_saved}, "
            f"{res.duration_sec}s{', ' + res.engine if res.engine else ''}, RAG {res.rag or '-'}{', ' + res.cleaned if res.cleaned else ''}){'  ' + res.error if res.error else ''}"
        )
        return res


def _format_report(results: List[ConversionResult], skipped: int, elapsed: float, vision_note: str) -> str:
    ok = [r for r in results if r.success]
    bad = [r for r in results if not r.success]
    L = [
        "=" * 70, "  📚 CONVERSION REPORT", "=" * 70,
        f"  ✅ Converted:      {len(ok)}   (fitness: {sum(r.category == 'fitness' for r in ok)})",
        f"  ⏭  Skipped (.md already exists): {skipped}",
        f"  ❌ Failed:         {len(bad)}",
        f"  📄 Pages: {sum(r.pages for r in ok)} · OCR pages: {sum(r.ocr_pages for r in ok)} · "
        f"OCR screenshots: {sum(r.screenshot_ocr for r in ok)} · images saved: {sum(r.images_saved for r in ok)}",
        f"  ⏱  Time: {elapsed:.0f}s",
    ]
    if RAG_AUTO_INGEST and ok:
        L.append(f"  🗂  Added to RAG: {sum(r.rag == 'ok' for r in ok)}/{len(ok)}"
                 + ("" if all(r.rag == 'ok' for r in ok) else f"  ({next(r.rag for r in ok if r.rag != 'ok')})"))
    if vision_note:
        L.append(f"  👁  Vision: {vision_note}")
    for r in ok:
        L.append(f"  ✅ {r.filename}  ->  {Path(r.output_path).relative_to(OUTPUT_DIR) if r.output_path else ''}  ({r.duration_sec}s)")
    for r in bad:
        L.append(f"  ❌ {r.filename}\n       {r.error}")
    L += [f"  📂 {OUTPUT_DIR}", f"  📝 Log: {RUN_LOG}", "=" * 70]
    return "\n".join(L)


# ===================================================================
#  BACKGROUND JOB (so Jan does not time out while conversion runs)
# ===================================================================

class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.thread: Optional[threading.Thread] = None
        self.state = "idle"
        self.current = ""
        self.detail = ""
        self.done = 0
        self.total = 0
        self.started = 0.0
        self.report = ""
        self.stop_requested = False

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self, items, skipped: int) -> str:
        with self.lock:
            if self.running():
                return "⏳ A conversion is already running – ask conversion_status()."
            self.state, self.done, self.total = "running", 0, len(items)
            self.started, self.report, self.stop_requested = time.time(), "", False
            self.thread = threading.Thread(target=self._run, args=(items, skipped), daemon=True)
            self.thread.start()
        return (f"🚀 Started: {len(items)} books queued, {skipped} already done (skipped).\n"
                f"Progress: tool conversion_status(). Log: {RUN_LOG}")

    def start_task(self, label: str, fn) -> str:
        """Starts any job in the background (e.g. adding image descriptions)."""
        with self.lock:
            if self.running():
                return "⏳ Something is already running – ask conversion_status()."
            self.state, self.done, self.total = "running", 0, 1
            self.started, self.report, self.stop_requested = time.time(), "", False
            self.current = label

            def run():
                with contextlib.redirect_stdout(sys.stderr):
                    try:
                        self.report = fn(lambda d: setattr(self, "detail", d))
                    except Exception as exc:
                        self.report = f"❌ {type(exc).__name__}: {exc}"
                self.done, self.state, self.current, self.detail = 1, "finished", "", ""
            self.thread = threading.Thread(target=run, daemon=True)
            self.thread.start()
        return f"🚀 Started: {label}. Progress: conversion_status()."

    def _run(self, items, skipped: int):
        conv = BookConverter()
        results: List[ConversionResult] = []
        _append_run_log(f"=== START: {len(items)} books ===")
        with contextlib.redirect_stdout(sys.stderr):   # nothing from libraries may reach the MCP stdout
            for src, cat, dst in items:
                if self.stop_requested:
                    break
                self.current = src.name
                self.detail = ""
                results.append(conv.convert_one(src, cat, dst, progress=lambda d: setattr(self, "detail", d)))
                self.done += 1
        v = conv._vision
        note = "" if v is None else (f"model {v.model}" if v.enabled else v.reason)
        self.report = _format_report(results, skipped, time.time() - self.started, note)
        self.state = "stopped" if self.stop_requested else "finished"
        self.current = self.detail = ""
        _append_run_log(f"=== END: {sum(r.success for r in results)} OK, {sum(not r.success for r in results)} FAIL ===")

    def status(self) -> str:
        if self.state == "idle":
            return "💤 Nothing is running. Start convert_all_books()."
        if self.running():
            el = time.time() - self.started
            eta = ""
            if self.done:
                eta = f", estimated ~{(el / self.done) * (self.total - self.done) / 60:.0f} min"
            return (f"⏳ Running: {self.done}/{self.total} done ({el / 60:.1f} min{eta})\n"
                    f"   Current: {self.current} {('– ' + self.detail) if self.detail else ''}")
        return self.report or f"State: {self.state}"


JOB = Job()


def _find_input(filename: str) -> Optional[Path]:
    p = INPUT_DIR / filename
    if p.is_file():
        return p
    want = _norm(Path(filename).stem)
    for f in _list_input_files():
        if f.name.lower() == filename.lower() or _norm(f.stem) == want:
            return f
    cands = [f for f in _list_input_files() if want and want in _norm(f.stem)]
    return cands[0] if len(cands) == 1 else None


def reconvert_cli(args: list, force: bool = False) -> None:
    """--reconvert "part of the name" [--engine docling|standard]: convert ONE already converted book again from its
    original (Input_Books or Input_Done), e.g. with Docling for its tables. The old .md is moved to
    MCP\\Backup\\reconvert\\ (nothing deleted); cleanup and RAG run as for a new book."""
    global PDF_ENGINE
    i = args.index("--reconvert")
    want = args[i + 1] if i + 1 < len(args) else ""
    if "--engine" in args and args.index("--engine") + 1 < len(args):
        PDF_ENGINE = args[args.index("--engine") + 1].lower()
    else:
        PDF_ENGINE = "docling"
    roots = [INPUT_DIR, DONE_DIR]
    key = _norm(Path(want).stem)
    hits = []
    for root in roots:
        if root.exists() and key:
            hits += [(root, f) for f in root.rglob("*") if f.is_file() and f.suffix.lower() == ".pdf" and key in _norm(f.stem)]
    if not hits:
        print(f"❌ No original PDF matching '{want}' in Input_Books or Input_Done."); sys.exit(1)
    if len(hits) > 1:
        exact = [h for h in hits if _norm(h[1].stem) == key]
        if len(exact) != 1:
            print(f"❌ {len(hits)} books match '{want}' – write more of the name:")
            for _, f in hits[:15]:
                print(f"   {f.name}")
            sys.exit(1)
        hits = exact
    root, src = hits[0]
    cat = _detect_category(src, root)
    dst = _output_path(src, cat, root)
    print(f"📖 {src.relative_to(root)}  →  {dst.relative_to(OUTPUT_DIR)}   (engine: {PDF_ENGINE})", flush=True)
    if dst.exists():
        bk = ROOT_DIR / "Backup" / "reconvert" / f"{datetime.now():%Y%m%d_%H%M%S}" / dst.relative_to(OUTPUT_DIR)
        bk.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dst), str(bk))
        print(f"   old version kept: {bk}", flush=True)
    t0 = time.time()
    r = BookConverter().convert_one(src, cat, dst, progress=lambda d: _status_line(d))
    print(file=sys.stderr)
    print(_format_report([r], 0, time.time() - t0, ""))
    if r.success:
        print(f"   engine used: {r.engine or 'standard'} · pages {r.pages} · RAG {r.rag or '-'}")


# ===================================================================
#  ENVIRONMENT CHECK
# ===================================================================

def environment_report() -> str:
    ok = lambda b: "✅" if b else "❌"
    tess = _tesseract_ok()
    L = ["=" * 60, "  🔍 ENVIRONMENT CHECK", "=" * 60,
         f"  Python:         {sys.version.split()[0]}  ({sys.executable})",
         f"  MCP SDK:        {ok(MCP_AVAILABLE)} {MCP_FLAVOR or 'not installed (pip install mcp)'}",
         f"  PyMuPDF:        {ok(fitz is not None)} {getattr(fitz, '__version__', '') if fitz else 'pip install pymupdf'}",
         f"  Pillow:         {ok(Image is not None)}",
         f"  pytesseract:    {ok(pytesseract is not None)}",
         f"  Tesseract:      {ok(tess)} {TESSERACT_CMD}" + (f"  (language: {_ocr_lang()})" if tess else "  -> install the UB-Mannheim Tesseract"),
         f"  ebooklib:       {ok(ebooklib is not None)}",
         f"  BeautifulSoup:  {ok(BeautifulSoup is not None)}",
         f"  markdownify:    {ok(html2md is not None)}"]
    v = JanVision()
    L.append(f"  Vision model:   {'✅ found ' + v.model + ' (whether it accepts IMAGES: --vision-test)' if v.enabled else '⚪ ' + v.reason}  (only needed for fitness)")
    files = _list_input_files()
    L.append(f"  INPUT_DIR:      {ok(INPUT_DIR.exists())} {INPUT_DIR}  ({len(files)} books)")
    L.append(f"  OUTPUT_DIR:     {ok(OUTPUT_DIR.exists())} {OUTPUT_DIR}")
    L.append(f"  Fitness folders: {', '.join(sorted(FITNESS_FOLDERS))}")
    why = _rag_ready()
    L.append(f"  RAG auto-ingest:  {'✅ ' + str(RAG_DB_PATH) if not why else '⚪ ' + why}")
    L.append("=" * 60)
    return "\n".join(L)


def add_figures_existing(domain: str = "", progress=print) -> str:
    """Books converted before figures were kept: take the figures from the original PDF (in Input_Done or
    Input_Books) and put links right after the matching <!-- page N --> marker. Text is not touched.
    Pages that already have figures are skipped, so it is safe to run again. Also takes drawn (vector) diagrams
    that sit next to a "Figure N.N" caption. EPUB books have no page markers -> skipped."""
    if fitz is None:
        return "❌ PyMuPDF is not installed"
    originals: Dict[str, Path] = {}
    for root in (DONE_DIR, INPUT_DIR):
        if root.exists():
            for f in root.rglob("*.pdf"):
                originals.setdefault(_norm(f.stem), f)
    base = OUTPUT_DIR / domain if domain else OUTPUT_DIR
    mds = sorted(p for p in base.rglob("*.md") if "_Knowledge" not in p.parts and not p.name.startswith("_"))
    done = skipped = no_orig = figs = 0
    for n, md in enumerate(mds, 1):
        assets = md.parent / (md.stem + "_images")
        have_pages = {int(m.group(1)) for m in (re.match(r"f(\d{4})_", f.name) for f in assets.glob("f*")) if m} \
            if assets.exists() else set()
        mark = assets / ".vector_done"
        if mark.exists():
            skipped += 1
            continue
        src = originals.get(_norm(md.stem))
        if src is None:
            no_orig += 1
            continue
        if disk_problem():
            return f"⚠ {disk_problem()} – stopped after {done} books"
        text = md.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"<!-- (?:page|strana) \d+ -->", text):
            skipped += 1
            continue
        if progress is print:
            _status_line(f"[{n}/{len(mds)}] {md.name}")
        else:
            progress(f"[{n}/{len(mds)}] {md.name}")
        try:
            doc = fitz.open(str(src))
        except Exception as e:
            logger.warning("%s: %s", src.name, e)
            continue
        add: Dict[int, List[str]] = {}
        count = 0
        for i in range(len(doc)):
            if count >= FIGURE_MAX_PER_BOOK:
                break
            page = doc[i]
            if (i + 1) in have_pages:
                continue                                    # this page already has its figures
            ptxt = page.get_text("text")
            if len(ptxt.strip()) < TEXT_THRESHOLD:
                continue                                    # scanned page: the image is the page itself
            area = abs(page.rect) or 1
            caps = _CAPTION_RE.findall(ptxt)
            seen = set()
            k = 0
            with contextlib.suppress(Exception):
                for info in page.get_image_info():
                    r = fitz.Rect(info["bbox"]) & page.rect
                    key = tuple(round(v) for v in r)
                    if r.is_empty or abs(r) / area < BIG_IMAGE_RATIO or key in seen:
                        continue
                    seen.add(key)
                    pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), clip=r)
                    if min(pix.width, pix.height) < FIGURE_MIN_PX:
                        continue
                    if OCR_SCREENSHOTS and pytesseract is not None:
                        shot = _ocr_image(_pix_to_pil(page.get_pixmap(matrix=fitz.Matrix(300 / 72, 300 / 72), clip=r)), min_conf=65)
                        if len(shot) >= 20 and _looks_like_code(shot):
                            continue                        # code screenshot – its text is already in the .md
                    assets.mkdir(parents=True, exist_ok=True)
                    name = f"f{i + 1:04d}_{k + 1}.png"
                    pix.save(str(assets / name))
                    cap = (caps[k] if k < len(caps) else "").strip() or f"page {i + 1} figure {k + 1}"
                    add.setdefault(i + 1, []).append(_figure_md(name, assets.name, cap).strip("\n"))
                    k += 1
                    count += 1
            big = [fitz.Rect(x["bbox"]) for x in page.get_image_info()] if hasattr(page, "get_image_info") else []
            for v, (r, cap) in enumerate(_vector_figures(page, big)[:4]):
                if count >= FIGURE_MAX_PER_BOOK:
                    break
                assets.mkdir(parents=True, exist_ok=True)
                name = f"f{i + 1:04d}_v{v + 1}.png"
                page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=r).save(str(assets / name))
                add.setdefault(i + 1, []).append(_figure_md(name, assets.name, cap).strip("\n"))
                count += 1
        doc.close()
        if assets.exists():
            mark.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
        if not add:
            continue

        def put(m):
            nxt = add.get(int(m.group(1)))
            return m.group(0) + ("\n\n" + "\n\n".join(nxt) + "\n" if nxt else "")
        new = re.sub(r"<!-- (?:page|strana) (\d+) -->", put, text)
        tmp = md.with_suffix(".md.part")
        tmp.write_text(new, encoding="utf-8")
        tmp.replace(md)
        done += 1
        figs += count
        _append_run_log(f"FIGURES {md.relative_to(OUTPUT_DIR)}: {count} added from {src.name}")
    return (f"\n🖼  Figures added to {done} books ({figs} images) · already had images / no page markers: {skipped} · "
            f"original PDF not found: {no_orig}\n"
            + ("   ⚠ The changed books must be (re)added to RAG: build_rag_db.py or --rag-ingest-missing" if done else ""))


def move_done_books() -> str:
    """Moves books that are already converted and cleaned from Input_Books to Input_Done (deletes nothing)."""
    done_dir = DONE_DIR
    plan = BookConverter(use_vision=False).plan()
    moved, skipped, log = 0, [], []
    for src, cat, dst, done in plan:
        if not done:
            continue
        with contextlib.suppress(Exception):
            if not re.search(r"<!-- (cleaned|sredjeno):", Path(done).read_text(encoding="utf-8", errors="replace")[:800]):
                skipped.append(src.name)
                continue
        rel = src.relative_to(INPUT_DIR)
        tgt = done_dir / rel
        if tgt.exists():
            skipped.append(src.name)
            continue
        tgt.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(tgt))
        moved += 1
        log.append(f"{rel}\t->\t{Path(done).relative_to(OUTPUT_DIR) if Path(done).is_relative_to(OUTPUT_DIR) else done}")
    if log:
        done_dir.mkdir(exist_ok=True)
        with open(done_dir / "_moved.txt", "a", encoding="utf-8") as f:
            f.write("\n".join(log) + "\n")
    left = sum(1 for *_, d in plan if not d)
    return (f"📦 Moved to {done_dir}: {moved}" + (f" · skipped (not cleaned or already exists): {len(skipped)}" if skipped else "")
            + f"\n⏳ Waiting for conversion in Input_Books: {left}")


def pending_report(dry: bool = False) -> str:
    plan = BookConverter(use_vision=False).plan()
    todo = [(s, c, d) for s, c, d, done in plan if not done]
    L = [f"📚 Total in {INPUT_DIR}: {len(plan)} · already done: {len(plan) - len(todo)} · waiting: {len(todo)}"]
    for s, c, d in todo:
        tag = "🏋️ fitness" if c == "fitness" else "📖 text    "
        line = f"  {tag}  {s.relative_to(INPUT_DIR)}"
        if dry:
            line += f"\n              -> {d.relative_to(OUTPUT_DIR)}"
        L.append(line)
    return "\n".join(L)


# ===================================================================
#  MCP SERVER
# ===================================================================

def create_mcp_server():
    if not MCP_AVAILABLE:
        return None
    mcp = MCPServerClass(
        "books-mcp",
        instructions=(
            "Converts books (PDF/EPUB/TXT) from Input_Books to Markdown in Documents, with OCR. "
            "convert_all_books runs in the background – check conversion_status afterwards. "
            "Fitness books (folder Input_Books/fitness) keep their images and an exercise catalogue."
        ),
    )

    @mcp.tool()
    def convert_all_books(force: bool = False) -> str:
        """Starts the conversion of all books in Input_Books (all subfolders) in the BACKGROUND.
        Already converted books are skipped (force=True to redo them).
        Returns immediately; progress and report via conversion_status()."""
        plan = BookConverter(use_vision=False).plan(force=force)
        todo = [(s, c, d) for s, c, d, done in plan if not done]
        if not todo:
            return f"✅ Nothing new – all {len(plan)} books are already converted."
        return JOB.start(todo, len(plan) - len(todo))

    @mcp.tool()
    def convert_single_book(filename: str, force: bool = True) -> str:
        """Converts one book (file name, part of the name or path relative to Input_Books) in the background."""
        src = _find_input(filename)
        if src is None:
            return f"❌ Cannot find '{filename}' u {INPUT_DIR}. Try list_pending_books()."
        cat = _detect_category(src)
        dst = _output_path(src, cat)
        if not force and dst.exists():
            return f"⏭ Already exists: {dst}"
        return JOB.start([(src, cat, dst)], 0)

    @mcp.tool()
    def conversion_status() -> str:
        """Progress of the current conversion or the report of the last one."""
        return JOB.status()

    @mcp.tool()
    def clean_existing_md(domain: str = "", limit: int = 0, llm: bool = True, force: bool = False) -> str:
        """Cleans existing .md (code into blocks, headers/page numbers out, headings, broken code -> Qwen
        indentation only, PEP 8), keeps the originals in _original_md.zip and re-adds to RAG. In the background."""
        return JOB.start_task(f"cleanup of .md {domain or 'all'}",
                              lambda pr: clean_existing(domain, limit, llm, force, progress=pr))

    @mcp.tool()
    def rejected_code_report() -> str:
        """Overview of code Qwen could not fix (by reason, error, book + examples)."""
        return rejects_report()

    @mcp.tool()
    def rag_sync_missing() -> str:
        """Adds every .md in Documents that is not in the Local-Rag database yet (in the background).
        Deletes nothing from the database."""
        return JOB.start_task("adding to RAG", rag_ingest_missing)

    @mcp.tool()
    def stop_conversion() -> str:
        """Stops the conversion after the book that is being processed."""
        if not JOB.running():
            return "Nothing is running."
        JOB.stop_requested = True
        return f"🛑 Stopping after: {JOB.current}"

    @mcp.tool()
    def find_page(book: str, passage: str) -> str:
        """Book and PAGE of a passage – call it for every source you cite. 'book' = the filePath that the
        local-rag search returned (or part of the book name), 'passage' = the found text (its first sentences
        are enough). Answer then as: (Book title, p. N). EPUB/HTML books have no pages: the section is given."""
        import cite
        return cite.cite_text(cite.page_for(book, passage, OUTPUT_DIR))

    @mcp.tool()
    def list_pending_books() -> str:
        """Books in Input_Books that are not converted yet, with their category (text/fitness)."""
        return pending_report(dry=True)

    @mcp.tool()
    def check_ocr_environment() -> str:
        """Checks packages, Tesseract, the vision model and folders."""
        return environment_report()

    @mcp.tool()
    def get_fitness_exercises(source_file: Optional[str] = None, category: Optional[str] = None,
                              search: Optional[str] = None, limit: int = 100) -> str:
        """Searches the exercise catalogue (fitness_assets.db). Filters: book, category, text in name/muscles."""
        if not FITNESS_DB.exists():
            return f"The fitness database does not exist yet ({FITNESS_DB}). It is created when a fitness book is converted with vision available."
        q = ("SELECT id, source_file, page_index, exercise_name, category, muscles, image_path "
             "FROM exercises WHERE 1=1")
        params: list = []
        if source_file:
            q += " AND source_file LIKE ?"; params.append(f"%{source_file}%")
        if category:
            q += " AND category LIKE ?"; params.append(f"%{category}%")
        if search:
            q += " AND (exercise_name LIKE ? OR muscles LIKE ? OR description LIKE ?)"; params += [f"%{search}%"] * 3
        q += " ORDER BY exercise_name LIMIT ?"; params.append(int(limit))
        try:
            with _db() as conn:
                rows = conn.execute(q, params).fetchall()
        except Exception as exc:
            return f"❌ Database error: {exc}"
        if not rows:
            return "No results for this filter."
        L = [f"🏋️ {len(rows)} exercises", f"{'ID':<5}{'Exercise':<28}{'Group':<12}{'Muscles':<30}Book / page / image"]
        for rid, src, pg, name, cat, mus, img in rows:
            L.append(f"{rid:<5}{(name or '-')[:27]:<28}{(cat or '-')[:11]:<12}{(mus or '-')[:29]:<30}{src} / {pg} / {img}")
        return "\n".join(L)

    @mcp.tool()
    def describe_pending_images(limit: int = 0) -> str:
        """Sends exercise images without a description to the vision model,
        stores the description in the database and in the .md. Runs in the background; limit=0 means all."""
        return JOB.start_task("describing images from the database", lambda pr: describe_pending(limit, pr))

    @mcp.tool()
    def test_fitness_db() -> str:
        """Tests the fitness database: integrity, images (BLOB) open, hash, duplicates, description status."""
        return test_fitness_db_fn()

    @mcp.tool()
    def find_same_exercises(min_books: int = 2, limit: int = 60) -> str:
        """Finds the same/similar exercises that appear in several books
        (by normalised name and by visually almost identical images)."""
        return exercise_overview(min_books, limit)

    return mcp


# ===================================================================
#  CLI
# ===================================================================

OLD_FLAGS = {"--sredi-postojece": "--clean-existing", "--sredi-fajl": "--clean-file", "--duplikati": "--duplicates",
             "--duplikati-iskljuci": "--duplicates-apply", "--izvestaj-odbijenih": "--rejected-report",
             "--premesti-gotove": "--move-done", "--oblast": "--domain", "--bez-llm": "--no-llm", "--bez-rag": "--no-rag"}


def _cli(args: List[str]) -> None:
    args = [OLD_FLAGS.get(a, a) for a in args]
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    force = "--force" in args
    if "--check" in args:
        print(environment_report()); return
    if "--pending" in args or "--dry-run" in args:
        print(pending_report(dry="--dry-run" in args)); return
    if "--duplicates" in args:
        print(dup_scan(args[args.index("--domain") + 1] if "--domain" in args else ""))
        return
    if "--add-figures" in args:
        print(add_figures_existing(args[args.index("--domain") + 1] if "--domain" in args else ""))
        return
    if "--move-done" in args:
        print(move_done_books())
        return
    if "--duplicates-apply" in args:
        print(dup_apply())
        return
    if "--rejected-report" in args:
        print(rejects_report())
        return
    if "--clean-existing" in args:
        domain = args[args.index("--domain") + 1] if "--domain" in args else ""
        lim = int(args[args.index("--limit") + 1]) if "--limit" in args else 0
        try:
            print(clean_existing(domain, lim, use_llm="--no-llm" not in args, force=force,
                                  progress=lambda d: _status_line(d),
                                  echo=lambda m: print(m, flush=True)))
        except KeyboardInterrupt:
            print("\n🛑 Interrupted – cleaned files are kept, the next run continues.")
        return
    if "--clean-file" in args:
        raw = Path(args[args.index("--clean-file") + 1])
        cands = [raw, Path.cwd() / raw, OUTPUT_DIR / raw, SCRIPT_DIR / raw, ROOT_DIR / raw, OUTPUT_DIR.parent / raw]
        p = next((c.resolve() for c in cands if c.is_file()), None)
        if p is None:
            print(f"❌ File not found: {raw}")
            return
        _archive_original(p)
        use = "--no-llm" not in args
        if use and CLEAN_LLM != "0":
            print(f"🔌 Qwen server: {JAN_API_URL}", flush=True)
            llm = _clean_llm()
            print(f"   model: {_text_model() if llm else '– not reachable, working without the model'}", flush=True)
        t0 = time.time()
        print(f"🧹 Cleaning {p.name} ({p.stat().st_size / 1e6:.1f} MB)…", flush=True)
        r = clean_file(p, use_llm=use, force=force,
                       progress=lambda d: _status_line(f"{d}  ({time.time() - t0:.0f}s)"))
        print(file=sys.stderr)
        print(f"✅ {r}  ({time.time() - t0:.0f}s)")
        if RAG_AUTO_INGEST and "--no-rag" not in args:
            print("🗂  Adding the cleaned version to RAG (replaces the old one)…", flush=True)
            print(f"   RAG: {rag_ingest(p)}  ({time.time() - t0:.0f}s)")
        return
    if "--vision-test" in args:
        print(vision_test()); return
    if "--rag-missing" in args:
        miss = rag_missing()
        print(f"🗂  Not in the RAG database: {len(miss)}")
        for m in miss:
            print("   ", m)
        return
    if "--rag-ingest-missing" in args:
        print(rag_ingest_missing(progress=lambda d: _status_line(d)))
        return
    if "--db-test" in args:
        print(test_fitness_db_fn()); return
    if "--describe-pending" in args:
        print(describe_pending(progress=lambda d: _status_line(d))); return
    if "--export-image" in args:
        print(export_image(int(args[args.index("--export-image") + 1]))); return
    if "--exercises" in args:
        print(exercise_overview()); return
    if "--convert-single" in args:
        i = args.index("--convert-single")
        if i + 1 >= len(args):
            print("❌ --convert-single \"file name\""); sys.exit(1)
        src = _find_input(args[i + 1])
        if src is None:
            print(f"❌ Not found: {args[i + 1]}"); sys.exit(1)
        cat = _detect_category(src)
        dst = _output_path(src, cat)
        if dst.exists() and not force:
            print(f"⏭ Already exists: {dst}  (add --force)"); return
        t0 = time.time()
        r = BookConverter().convert_one(src, cat, dst, progress=lambda d: _status_line(d))
        print(file=sys.stderr)
        print(_format_report([r], 0, time.time() - t0, "")); return
    if "--reconvert" in args:
        return reconvert_cli(args, force)
    if "--convert-all" in args or "--cli" in args:
        conv = BookConverter()
        plan = conv.plan(force=force)
        todo = [(s, c, d) for s, c, d, done in plan if not done]
        print(f"📚 {len(todo)} to convert, {len(plan) - len(todo)} skipped (already exist).", flush=True)
        results, t0 = [], time.time()
        try:
            for n, (s, c, d) in enumerate(todo, 1):
                why = disk_problem()
                if why:
                    print(f"\n🛑 {why}", flush=True)
                    break
                print(f"[{n}/{len(todo)}] {'🏋️' if c == 'fitness' else '📖'} {s.relative_to(INPUT_DIR)}", flush=True)
                r = conv.convert_one(s, c, d, progress=lambda x: _status_line(x, 6))
                print("", file=sys.stderr)
                rag_note = "" if (not r.success or not RAG_AUTO_INGEST or r.rag in ("ok", "")) else f" · ⚠ NOT added to RAG: {str(r.rag)[:120]}"
                print(f"      {'✅' if r.success else '❌ ' + r.error} ({r.duration_sec}s){rag_note}", flush=True)
                results.append(r)
                why = disk_problem(str(r.rag))
                if why:
                    print(f"\n🛑 {why}", flush=True)
                    break
        except KeyboardInterrupt:
            print("\n🛑 Interrupted (Ctrl+C) – finished books are kept, the next run continues.")
        v = conv._vision
        print(_format_report(results, len(plan) - len(todo), time.time() - t0,
                             "" if v is None else (f"model {v.model}" if v.enabled else v.reason)))
        return
    print(__doc__)


CLI_FLAGS = {"--reconvert", "--engine", "--add-figures", "--move-done", "--duplicates", "--duplicates-apply", "--rejected-report", "--clean-existing", "--clean-file", "--vision-test", "--rag-missing", "--rag-ingest-missing", "--db-test", "--describe-pending", "--export-image", "--exercises", "--check", "--pending", "--dry-run", "--convert-all", "--convert-single", "--cli", "--help", "-h"}


def main() -> None:
    args = [OLD_FLAGS.get(a, a) for a in sys.argv[1:]]
    if any(a in CLI_FLAGS for a in args):
        _cli(args)
        return
    server = create_mcp_server()
    if server is None:
        logger.error("MCP SDK is not installed. Run:  \"%s\" -m pip install mcp", sys.executable)
        sys.exit(1)
    logger.info("books-mcp start (%s) | IN=%s | OUT=%s", MCP_FLAVOR, INPUT_DIR, OUTPUT_DIR)
    server.run()


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):        # Windows pipes/files are cp1252: never crash on emoji
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    main()
