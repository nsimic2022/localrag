"""
config.py – ONE place for every LocalRAG setting.

  MCP\\settings.json   every value changed in the panel (⚙ Settings); paths inside the MCP folder are stored relative,
                      so the folder can be copied anywhere
  MCP\\secrets.dat     API keys, encrypted for this Windows user (DPAPI) – never in settings.json, never in chat apps

Every script does `import config` first: the saved values are put into the environment, the bundled tools in
MCP\\runtime (Python, Node.js, Tesseract) are put first on PATH, and the active LLM profile becomes
JAN_API_URL / JAN_MODEL / JAN_API_KEY (+ LLM_API_*). The scripts themselves keep reading os.environ as before.

Order for every setting: value saved in the panel  >  environment variable (setx …)  >  default below.
"""
from __future__ import annotations

import base64
import contextlib
import ctypes
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP = Path(__file__).resolve().parent
ROOT = APP.parent if APP.name.lower() == "app" else APP
SETTINGS_FILE = ROOT / "settings.json"
SECRETS_FILE = ROOT / "secrets.dat"
RUNTIME = ROOT / "runtime"
WIN = sys.platform == "win32"


@dataclass
class S:
    key: str
    group: str
    label: str
    type: str = "str"           # str | int | float | bool | choice | path | file | text
    default: str = ""
    help: str = ""
    choices: list = field(default_factory=list)     # [(value, label)]
    min: float | None = None
    max: float | None = None
    advanced: bool = False
    rebuild: bool = False       # changing it means the RAG database must be built again
    restart: str = ""           # "chat" = chat apps must restart their servers, "panel" = restart the panel
    legacy: list = field(default_factory=list)      # old names still read


GROUPS = [
    ("folders", "Folders", "Where books, converted text, the database and models live. Inside the MCP folder they are stored relative, so the folder can move."),
    ("tools", "Tools (runtime)", "Programs LocalRAG uses. Empty = the copy in MCP\\runtime (downloaded from ⚙ Components), otherwise what is installed on Windows."),
    ("convert", "Converting books", "PDF/EPUB/HTML → Markdown."),
    ("clean", "Cleanup", "Rules that repair converted text, and the LLM repair of broken code."),
    ("rag", "RAG database & search", "The search model and how results are found. Settings marked ⚠ need the database built again."),
    ("rerank", "Reranker", "Puts the best search results first."),
    ("distil", "Destileria", "Distilling all knowledge of an area into one reference."),
    ("knowledge", "Encyclopedia", "One page per topic, written from the books."),
    ("cards", "Anki cards", "Cards made from distilled knowledge and encyclopedia pages."),
    ("panel", "Panel", "This window."),
]

B = [("1", "on"), ("0", "off")]
SCHEMA: list[S] = [
    # folders
    S("INPUT_DIR", "folders", "Books to convert", "path", "Input_Books", "New books go here, one folder per area (e.g. Input_Books\\Medicine).", legacy=["ULAZ_DIR"]),
    S("DONE_DIR", "folders", "Converted originals", "path", "Input_Done", "Originals are moved here after converting (never deleted)."),
    S("OUTPUT_DIR", "folders", "Converted books (Markdown)", "path", "Documents", "The text of every book; the RAG database is built from it.", restart="chat"),
    S("RAG_DB_PATH", "folders", "RAG database", "path", "RAG_DB", "The vector database (LanceDB).", restart="chat"),
    S("RAG_CACHE_DIR", "folders", "Models", "path", "Models", "Search model, reranker, Docling models.", restart="chat"),
    S("KNOWLEDGE_DIR", "folders", "Encyclopedia pages", "path", "Documents\\_Knowledge", "", legacy=["ZNANJE_DIR"], advanced=True),
    # tools
    S("PYTHON_EXE", "tools", "Python", "file", "", "Used for every LocalRAG script and for the chat apps' servers. Empty = MCP\\runtime\\python.", restart="chat"),
    S("NODE_DIR", "tools", "Node.js folder", "path", "", "Folder with node.exe and npx.cmd. Empty = MCP\\runtime\\node.", restart="chat"),
    S("TESSERACT_CMD", "tools", "Tesseract OCR", "file", "", "tesseract.exe for scanned books. Empty = MCP\\runtime\\tesseract, then C:\\Program Files\\Tesseract-OCR."),
    S("NPM_CACHE", "tools", "npm cache (Node packages)", "path", "runtime\\npm-cache", "mcp-local-rag and the other Node servers are kept here – inside the folder, so they move along and work offline.", advanced=True, restart="chat"),
    S("HF_ENDPOINT", "tools", "Model download site", "str", "https://huggingface.co", "Where models are downloaded from (a mirror if huggingface.co is blocked).", advanced=True),
    S("DISTILL_BASH_IMAGE", "tools", "Docker image for Destileria tests", "str", "destileria-bash", "", advanced=True),
    S("KNOWLEDGE_CODE_DOCKER_IMAGE", "tools", "Docker image for encyclopedia code tests", "str", "knowledge-code", "", legacy=["ZNANJE_KOD_DOCKER_IMAGE"], advanced=True),
    # convert
    S("PDF_ENGINE", "convert", "PDF engine", "choice", "standard", "Docling rebuilds tables and reads scans better (install it in ⚙ Components; fast on NVIDIA).",
      [("standard", "standard – PyMuPDF + Tesseract"), ("docling", "Docling – tables, layout, better OCR")]),
    S("OCR_LANG", "convert", "OCR language", "str", "auto", "Tesseract languages, e.g. eng, srp_latn+eng. auto = by the book's area."),
    S("OCR_SCREENSHOTS", "convert", "OCR text inside screenshots", "choice", "1", "", B),
    S("VISION", "convert", "Describe pictures with the LLM", "choice", "auto", "Fitness/exercise books: the LLM describes the photos.", [("auto", "auto"), ("1", "on"), ("0", "off")]),
    S("FIGURES", "convert", "Keep figures as images", "choice", "1", "", B),
    S("FIGURE_MIN_PX", "convert", "Smallest figure kept (px)", "int", "220", "", min=32, max=4000, advanced=True),
    S("FIGURE_MAX_PER_BOOK", "convert", "Most figures per book", "int", "400", "", min=0, max=10000, advanced=True),
    S("MIN_FREE_GB", "convert", "Stop when free disk falls below (GB)", "int", "8", "", min=1, max=1000),
    S("RAG_AUTO_INGEST", "convert", "Put converted books into the RAG database at once", "choice", "1", "", B),
    S("DOCLING_BATCH", "convert", "Docling pages per step", "int", "20", "Less = less memory.", min=1, max=500, advanced=True),
    S("DOCLING_OCR", "convert", "Docling OCR for scanned pages", "choice", "1", "", B, advanced=True),
    # clean
    S("CLEAN", "clean", "Clean converted books", "choice", "1", "", B, legacy=["SREDI"]),
    S("CLEAN_LLM", "clean", "LLM repairs broken code", "choice", "auto", "auto = only when the LLM server answers.", [("auto", "auto"), ("1", "on"), ("0", "off")], legacy=["SREDI_LLM"]),
    S("CLEAN_MARKERS", "clean", "Mark repaired places", "choice", "1", "", B, legacy=["SREDI_OZNACI"]),
    S("CLEAN_PEP8", "clean", "Format Python code (black)", "choice", "1", "", B, legacy=["SREDI_PEP8"]),
    S("CLEAN_PARALLEL", "clean", "LLM calls at once", "int", "6", "", min=1, max=64, legacy=["SREDI_PARALLEL"]),
    # rag
    S("RAG_MODEL_NAME", "rag", "Search model ⚠", "str", "Xenova/multilingual-e5-large", "Must stay the model the database was built with (RAG_DB\\_model.json).", rebuild=True, restart="chat"),
    S("RAG_DTYPE", "rag", "Model precision ⚠", "choice", "q8", "Must match the database.", [("q8", "q8 – fastest on the CPU"), ("fp16", "fp16 – for GPUs"), ("fp32", "fp32")], rebuild=True, restart="chat"),
    S("RAG_DEVICE", "rag", "Embedding runs on", "choice", "cpu", "GPU = any graphics card via DirectML; first run the GPU speed test.", [("cpu", "CPU"), ("dml", "GPU (DirectML: NVIDIA/AMD/Intel)")], restart="chat"),
    S("RAG_HYBRID_WEIGHT", "rag", "Keyword weight", "float", "0.6", "0 = only meaning (vectors), 1 = only exact words. 0.6 suits code and commands.", min=0, max=1, restart="chat"),
    S("RAG_MAX_DISTANCE", "rag", "Drop results farther than", "float", "", "Empty = keep all. Smaller = only close matches.", min=0.01, max=2, advanced=True, restart="chat"),
    S("RAG_GROUPING", "rag", "Group results", "choice", "", "", [("", "no grouping"), ("similar", "similar"), ("related", "related")], advanced=True, restart="chat"),
    S("RAG_MAX_FILES", "rag", "Most books per answer", "int", "", "Empty = no limit.", min=1, max=100, advanced=True, restart="chat"),
    S("MAX_FILE_SIZE", "rag", "Largest file in the database (bytes)", "int", "104857600", "", min=1, max=524288000, advanced=True, restart="chat"),
    S("CHUNK_MIN_LENGTH", "rag", "Shortest chunk (characters) ⚠", "int", "50", "", min=1, max=10000, advanced=True, rebuild=True, restart="chat"),
    S("EMBED_TITLE_PREFIX", "rag", "Put the book title in front of every chunk ⚠", "choice", "0", "", B, advanced=True, rebuild=True, restart="chat"),
    S("EMBED_HEADING_PREFIX", "rag", "Put the heading in front of every chunk ⚠", "choice", "0", "", B, advanced=True, rebuild=True, restart="chat"),
    S("IGNORE_PATHS", "rag", "Never index (JSON list of patterns)", "str", "", 'e.g. ["**/_reports/**"]', advanced=True, restart="chat"),
    # rerank
    S("RERANK_ENGINE", "rerank", "Reranker", "choice", "auto", "auto = local model if downloaded, otherwise the LLM.",
      [("auto", "auto"), ("local", "local model (bge-reranker)"), ("llm", "LLM"), ("off", "off")], restart="chat"),
    S("RAG_RERANK_TIMEOUT_MS", "rerank", "Wait at most (ms) per search", "int", "30000", "", min=1000, max=120000, restart="chat"),
    S("RERANK_MODEL", "rerank", "Local reranker model", "str", "onnx-community/bge-reranker-v2-m3-ONNX", "", advanced=True),
    S("RERANK_MODEL_FILE", "rerank", "Model file", "str", "onnx/model_quantized.onnx", "", advanced=True),
    S("RERANK_BATCH", "rerank", "Passages per batch", "int", "16", "", min=1, max=256, advanced=True),
    S("RERANK_MAX_TOKENS", "rerank", "Tokens per passage", "int", "384", "", min=64, max=8192, advanced=True),
    S("RERANK_MAX_CHARS", "rerank", "Characters per passage", "int", "1500", "", min=100, max=20000, advanced=True),
    S("RERANK_LLM_CHARS", "rerank", "Characters per passage for the LLM", "int", "900", "", min=100, max=20000, advanced=True),
    S("RERANK_TIMEOUT_S", "rerank", "LLM rerank timeout (s)", "int", "25", "", min=1, max=600, advanced=True),
    S("RERANK_NODE_TIMEOUT_S", "rerank", "Node reranker timeout (s)", "int", "25", "", min=1, max=600, advanced=True),
    # distil
    S("DISTILL_LANGUAGE", "distil", "Language of distilled knowledge", "str", "English", "e.g. Serbian (Latin script)."),
    S("DISTILL_PARALLEL", "distil", "LLM calls at once", "int", "8", "", min=1, max=64),
    S("DISTILL_GLEAN", "distil", "Second look at every chunk", "choice", "1", "Finds what the first pass missed; about twice the time.", B),
    S("DISTILL_AUDIT_PCT", "distil", "Audit sample (%)", "int", "5", "", min=0, max=100),
    S("DISTILL_CHUNK_CHARS", "distil", "Chunk size (characters)", "int", "3500", "Changing it makes Destileria read the books again.", min=500, max=20000, advanced=True),
    # knowledge
    S("KNOWLEDGE_LANGUAGE", "knowledge", "Language of the pages", "str", "English", "", legacy=["ZNANJE_JEZIK"]),
    S("KNOWLEDGE_MAX_SOURCE_CHARS", "knowledge", "Source text per topic (characters)", "int", "60000", "", min=5000, max=500000, legacy=["ZNANJE_MAX_IZVORA"]),
    S("KNOWLEDGE_MAX_TOKENS", "knowledge", "Longest page (tokens)", "int", "8000", "", min=500, max=64000, legacy=["ZNANJE_MAX_TOKENS"]),
    S("KNOWLEDGE_MAX_PER_BOOK", "knowledge", "Passages from one book", "int", "3", "", min=1, max=50, legacy=["ZNANJE_MAX_PO_KNJIZI"]),
    S("KNOWLEDGE_MAX_PASSAGES", "knowledge", "Passages per topic", "int", "40", "", min=1, max=500, legacy=["ZNANJE_MAX_ODLOMAKA"]),
    S("KNOWLEDGE_AUTO_RAG", "knowledge", "Put new pages into the RAG database", "choice", "1", "", B, legacy=["ZNANJE_AUTO_RAG"]),
    S("KNOWLEDGE_CODE_TEST", "knowledge", "Run code examples", "choice", "1", "", B, legacy=["ZNANJE_PROVERA_KODA"]),
    S("KNOWLEDGE_CODE_DOCKER", "knowledge", "Run them in Docker (safe)", "choice", "0", "Recommended when Docker Desktop is installed.", B, legacy=["ZNANJE_KOD_DOCKER"]),
    S("KNOWLEDGE_CODE_TIMEOUT", "knowledge", "Time per example (s)", "int", "", "Empty = 15 s, 30 s in Docker.", min=1, max=600, advanced=True, legacy=["ZNANJE_KOD_TIMEOUT"]),
    # cards
    S("LEARN_LANGUAGE", "cards", "Language of the cards", "str", "", "Empty = same as the encyclopedia."),
    S("LEARN_CARDS_PER_PAGE", "cards", "Cards per page", "int", "12", "", min=1, max=100),
    S("LEARN_CODE_IMAGES", "cards", "Code as images", "choice", "1", "Readable on the phone.", B),
    S("LEARN_CODE_STYLE", "cards", "Code colours", "str", "one-dark", "Any Pygments style.", advanced=True),
    S("LEARN_CODE_FONT", "cards", "Code font", "str", "", "Empty = Consolas/DejaVu Sans Mono.", advanced=True),
    S("LEARN_CODE_FONT_PX", "cards", "Code font size (px)", "int", "20", "", min=8, max=60, advanced=True),
    S("LEARN_CODE_WRAP", "cards", "Wrap code at (characters)", "int", "88", "", min=30, max=300, advanced=True),
    S("LEARN_IMAGE_FORMAT", "cards", "Image format", "choice", "png", "", [("png", "PNG"), ("webp", "WebP"), ("jpg", "JPEG")], advanced=True),
    # panel
    S("MCP_PANEL_PORT", "panel", "Panel port", "int", "8765", "", min=1024, max=65535, restart="panel", advanced=True),
    S("MCP_NO_BROWSER", "panel", "Do not open a window at start", "choice", "", "", [("", "open the window"), ("1", "do not open")], advanced=True),
]
BY_KEY = {s.key: s for s in SCHEMA}
_OLD_FOLDERS = {"Input_Books": "Ulaz_Knjige", "Input_Done": "Ulaz_Gotovo", "Documents": "Dokumenti", "Models": "Modeli"}

LLM_KINDS = {
    "openai": ("Any OpenAI-compatible server", ""),
    "datacenter": ("Server in the data centre (vLLM)", "http://10.254.249.12:8000/v1"),
    "ollama": ("Ollama on this computer", "http://127.0.0.1:11434/v1"),
    "lmstudio": ("LM Studio on this computer", "http://127.0.0.1:1234/v1"),
    "jan": ("Jan's own server", "http://127.0.0.1:1337/v1"),
}


# ---------------------------------------------------------------------------
#  Secrets – DPAPI on Windows (only this Windows user on this computer can read them)
# ---------------------------------------------------------------------------
class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    inp, out = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _BLOB()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, None, None, None, 0x01, ctypes.byref(out)):   # 0x01 = no UI
        raise OSError("DPAPI failed – the keys were saved by another Windows user or on another computer")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def load_secrets() -> dict:
    try:
        raw = SECRETS_FILE.read_bytes()
    except OSError:
        return {}
    try:
        if raw.startswith(b"DPAPI:"):
            raw = _dpapi(base64.b64decode(raw[6:]), False) if WIN else b"{}"
        elif raw.startswith(b"B64:"):
            raw = base64.b64decode(raw[4:])
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {"__unreadable__": True}


def save_secrets(sec: dict) -> None:
    sec = {k: v for k, v in sec.items() if v and not k.startswith("__")}
    raw = json.dumps(sec).encode("utf-8")
    data = b"DPAPI:" + base64.b64encode(_dpapi(raw, True)) if WIN else b"B64:" + base64.b64encode(raw)
    SECRETS_FILE.write_bytes(data)
    with contextlib.suppress(Exception):
        os.chmod(SECRETS_FILE, 0o600)


# ---------------------------------------------------------------------------
#  settings.json
# ---------------------------------------------------------------------------
def _rel(p: str) -> str:
    """Store paths inside the MCP folder relative – the folder can be copied anywhere."""
    if not p:
        return p
    with contextlib.suppress(Exception):
        q = Path(p)
        if q.is_absolute() and (q == ROOT or ROOT in q.resolve().parents):
            return str(q.resolve().relative_to(ROOT))
    return p


def _abs(p: str) -> str:
    if not p:
        return p
    q = Path(p.replace("\\", os.sep) if not WIN else p)
    return str(q if q.is_absolute() else ROOT / q)


def load() -> dict:
    try:
        d = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    d.setdefault("values", {})
    d.setdefault("llm", {"active": "", "profiles": []})
    if not SETTINGS_FILE.exists():
        _migrate(d)
    return d


def save(d: dict) -> None:
    out = {"version": 1, "values": {}, "llm": d.get("llm", {"active": "", "profiles": []}),
           "clients": d.get("clients", {})}
    for k, v in (d.get("values") or {}).items():
        s = BY_KEY.get(k)
        if not s:
            continue
        v = "" if v is None else str(v).strip()
        out["values"][k] = _rel(v) if s.type in ("path", "file") else v
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(SETTINGS_FILE)


def _migrate(d: dict) -> None:
    """First start of this version: take over app\\panel_settings.json and setx values."""
    old = {}
    for p in (APP / "panel_settings.json", ROOT / "panel_settings.json"):
        with contextlib.suppress(Exception):
            old.update(json.loads(p.read_text(encoding="utf-8")))
    for k, v in old.items():
        if k in BY_KEY and str(v).strip():
            d["values"][k] = str(v)
    url = old.get("JAN_API_URL") or os.environ.get("JAN_API_URL") or os.environ.get("LLM_API_URL")
    if url and not d["llm"]["profiles"]:
        base = re.sub(r"/chat/completions/?$", "", url.strip())
        d["llm"]["profiles"].append({"id": "imported", "name": "LLM server (from earlier settings)", "kind": "openai",
                                     "url": base, "model": old.get("JAN_MODEL") or os.environ.get("JAN_MODEL", "")})
        d["llm"]["active"] = "imported"


def validate(key: str, value: str) -> str:
    """Error text, or '' when the value is fine."""
    s = BY_KEY.get(key)
    if not s:
        return f"unknown setting {key}"
    v = "" if value is None else str(value).strip()
    if v == "":
        return ""
    if s.type in ("int", "float"):
        try:
            n = int(v) if s.type == "int" else float(v)
        except ValueError:
            return f"{s.label}: a {'whole ' if s.type == 'int' else ''}number is needed"
        if (s.min is not None and n < s.min) or (s.max is not None and n > s.max):
            return f"{s.label}: between {s.min:g} and {s.max:g}"
    if s.type == "choice" and s.choices and v not in [c[0] for c in s.choices]:
        return f"{s.label}: one of {', '.join(c[0] or '(empty)' for c in s.choices)}"
    if key == "IGNORE_PATHS":
        try:
            assert isinstance(json.loads(v), list)
        except Exception:
            return 'Never index: a JSON list, e.g. ["**/_reports/**"]'
    if any(c in v for c in "\r\n\0"):
        return f"{s.label}: one line only"
    return ""


# ---------------------------------------------------------------------------
#  Bundled tools
# ---------------------------------------------------------------------------
def runtime_python() -> Path | None:
    for pat in ("python/python.exe", "python/*/python.exe", "python/bin/python3", "python/*/bin/python3"):
        hits = sorted(RUNTIME.glob(pat))
        if hits:
            return hits[-1]
    return None


def runtime_node_dir() -> Path | None:
    for pat in ("node/node.exe", "node/*/node.exe", "node/bin/node", "node/*/bin/node"):
        hits = sorted(RUNTIME.glob(pat))
        if hits:
            return hits[-1].parent
    return None


def runtime_tesseract() -> Path | None:
    p = RUNTIME / "tesseract" / ("tesseract.exe" if WIN else "tesseract")
    return p if p.exists() else None


def python_exe(values: dict | None = None) -> str:
    v = (values or load()["values"]).get("PYTHON_EXE", "")
    if v and Path(_abs(v)).exists():
        return _abs(v)
    rp = runtime_python()
    return str(rp) if rp else sys.executable


def node_dir(values: dict | None = None) -> Path | None:
    v = (values or load()["values"]).get("NODE_DIR", "")
    if v and Path(_abs(v)).exists():
        return Path(_abs(v))
    rd = runtime_node_dir()
    if rd:
        return rd
    import shutil
    n = shutil.which("node")
    return Path(n).parent if n else None


def npx_cmd(values: dict | None = None) -> str:
    d = node_dir(values)
    if d:
        for n in ("npx.cmd", "npx"):
            if (d / n).exists():
                return str(d / n)
    return "npx"


# ---------------------------------------------------------------------------
#  LLM profiles
# ---------------------------------------------------------------------------
def active_llm(d: dict | None = None) -> dict:
    d = d or load()
    profs = d["llm"].get("profiles") or []
    p = next((x for x in profs if x.get("id") == d["llm"].get("active")), profs[0] if profs else None)
    return dict(p) if p else {}


def no_think() -> dict:
    """Request field that turns off Qwen's "thinking out loud" (faster, cleaner JSON). Servers that refuse unknown
    fields (e.g. OpenAI) get nothing – switch it off in the LLM profile."""
    return {"chat_template_kwargs": {"enable_thinking": False}} if os.environ.get("LLM_NO_THINK", "1") == "1" else {}


def chat_url(base: str) -> str:
    b = (base or "").strip().rstrip("/")
    return b if b.endswith("/chat/completions") else b + "/chat/completions"


# ---------------------------------------------------------------------------
#  apply(): settings -> environment (runs on `import config`)
# ---------------------------------------------------------------------------
def env_for(d: dict | None = None, secrets: dict | None = None) -> dict:
    """The environment values LocalRAG uses, from settings.json + secrets + defaults (not yet applied)."""
    d = d or load()
    vals = d.get("values", {})
    sec = load_secrets() if secrets is None else secrets
    env = {}
    for s in SCHEMA:
        v = vals.get(s.key, "")
        if v == "":
            ours = _set_by_us()
            for name in [s.key] + s.legacy:                 # setx / old names
                cur = os.environ.get(name, "") if name not in ours else ""
                v = cur or _ORIGINAL.get(name, "")
                if v:
                    break
        if v == "" and s.default != "":
            v = s.default
            if s.type == "path" and v in _OLD_FOLDERS and not (ROOT / v).exists() and (ROOT / _OLD_FOLDERS[v]).exists():
                v = _OLD_FOLDERS[v]                  # folder still has its old Serbian name
        if v == "":
            continue
        env[s.key] = _abs(v) if s.type in ("path", "file") else v
    env["DOCUMENTS"] = env.get("OUTPUT_DIR", "")
    # tools
    py = python_exe(vals)
    env["LOCALRAG_PYTHON"] = py
    nd = node_dir(vals)
    if nd:
        env["RAG_NPX"] = npx_cmd(vals)
        env["LOCALRAG_NODE_DIR"] = str(nd)
    if not vals.get("TESSERACT_CMD"):
        t = runtime_tesseract()
        if t:
            env["TESSERACT_CMD"] = str(t)
            env["TESSDATA_PREFIX"] = str(t.parent / "tessdata")
    env["npm_config_cache"] = env.get("NPM_CACHE", str(RUNTIME / "npm-cache"))
    env["npm_config_prefer_offline"] = "true"
    env["npm_config_update_notifier"] = "false"
    env["HF_HOME"] = str(Path(env.get("RAG_CACHE_DIR", str(ROOT / "Models"))) / "hf")
    env["MODEL_NAME"] = env.get("RAG_MODEL_NAME", "Xenova/multilingual-e5-large")
    env["DB_PATH"] = env.get("RAG_DB_PATH", "")
    env["CACHE_DIR"] = env.get("RAG_CACHE_DIR", "")
    env["BASE_DIR"] = env.get("OUTPUT_DIR", "")
    # LLM
    p = active_llm(d)
    if p.get("url"):
        url = chat_url(p["url"])
        env.update({"JAN_API_URL": url, "LLM_API_URL": url, "LOCALRAG_LLM_NAME": p.get("name", "")})
        if p.get("model"):
            env.update({"JAN_MODEL": p["model"], "LLM_MODEL": p["model"]})
        env["LLM_NO_THINK"] = "0" if p.get("no_think") is False else "1"
        key = sec.get("llm:" + p.get("id", ""))
        if key:
            env.update({"JAN_API_KEY": key, "LLM_API_KEY": key})
    return env


def _h(v: str) -> str:
    import hashlib
    return hashlib.sha1(v.encode("utf-8", "replace")).hexdigest()[:8]


def _set_by_us() -> set:
    """Keys whose current value was put there by apply() – here or in the parent process (the panel starting a job).
    Those are not 'setx' values (a value cleared in the panel goes back to its default); a key with any OTHER
    value was set on purpose by whoever started us and is respected."""
    out = set()
    for part in os.environ.get("LOCALRAG_APPLIED", "").split(","):
        k, _, h = part.partition("=")
        if k and os.environ.get(k) is not None and _h(os.environ[k]) == h:
            out.add(k)
    return out


_DERIVED = ("DB_PATH", "CACHE_DIR", "BASE_DIR", "MODEL_NAME", "HF_HOME", "DOCUMENTS", "npm_config_cache",
            "npm_config_prefer_offline", "npm_config_update_notifier", "TESSDATA_PREFIX")


_ORIGINAL: dict = {}             # values the user set outside LocalRAG (setx), before apply() replaced them


def _remember_original() -> None:
    with contextlib.suppress(Exception):
        _ORIGINAL.update(json.loads(os.environ.get("LOCALRAG_ORIGINAL", "{}")))
    ours = _set_by_us()
    for s in SCHEMA:
        for name in [s.key] + s.legacy:
            if os.environ.get(name) and name not in ours:
                _ORIGINAL[name] = os.environ[name]


def apply() -> dict:
    """Put the settings into os.environ (and the bundled tools first on PATH). Safe to call more than once."""
    _remember_original()
    for k in _set_by_us():                           # values set by an earlier apply() may be replaced
        os.environ.pop(k, None)
    os.environ.pop("LOCALRAG_APPLIED", None)
    try:
        env = env_for()
    except Exception as e:                           # a broken settings file must never stop the scripts
        print(f"⚠ settings.json not read: {e}", file=sys.stderr)
        return {}
    for k in _DERIVED:                               # derived values passed in on purpose win (e.g. a test's CACHE_DIR)
        if os.environ.get(k):
            env.pop(k, None)
    for k, v in env.items():
        os.environ[k] = v
    os.environ["LOCALRAG_APPLIED"] = ",".join(f"{k}={_h(v)}" for k, v in sorted(env.items()))
    os.environ["LOCALRAG_ORIGINAL"] = json.dumps(_ORIGINAL)
    paths = [str(Path(env["LOCALRAG_PYTHON"]).parent)]
    if env.get("LOCALRAG_NODE_DIR"):
        paths.insert(0, env["LOCALRAG_NODE_DIR"])
    if env.get("TESSERACT_CMD"):
        paths.append(str(Path(env["TESSERACT_CMD"]).parent))
    cur = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join([p for p in paths if p not in cur] + cur)
    return env


def describe() -> dict:
    """Everything the panel's Settings page needs (no secret values, only whether they are set)."""
    d = load()
    sec = load_secrets()
    env = env_for(d, sec)
    items = []
    for s in SCHEMA:
        saved = d["values"].get(s.key, "")
        items.append({**asdict(s), "value": saved, "effective": env.get(s.key, ""),
                      "source": "panel" if saved != "" else ("environment" if any(os.environ.get(n) and n not in _set_by_us()
                                                                                   for n in [s.key] + s.legacy) else "default")})
    profs = [{**p, "has_key": bool(sec.get("llm:" + p.get("id", "")))} for p in d["llm"].get("profiles", [])]
    return {"groups": [{"id": g, "name": n, "help": h} for g, n, h in GROUPS], "items": items,
            "llm": {"active": d["llm"].get("active", ""), "profiles": profs,
                    "kinds": [{"id": k, "name": v[0], "url": v[1]} for k, v in LLM_KINDS.items()]},
            "secrets_unreadable": bool(sec.get("__unreadable__")),
            "tools": {"python": env.get("LOCALRAG_PYTHON", ""), "node": env.get("LOCALRAG_NODE_DIR", ""),
                      "tesseract": env.get("TESSERACT_CMD", ""), "runtime": str(RUNTIME)},
            "file": str(SETTINGS_FILE)}


apply()
