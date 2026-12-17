#!/usr/bin/env python3
"""
move_pc.py – move the whole MCP folder to another computer without redoing anything.

  Old computer:   py app\\move_pc.py --prepare        writes MOVE_INFO.json + Reports\\move_prepare.md (copy command, checklist)
  New computer:   py app\\move_pc.py --check          what is installed, what is missing, does the RAG database fit this folder
                  py app\\move_pc.py --fix-paths      only if the folder is at a DIFFERENT path than before:
                                                     rewrites the book paths in the RAG database (no re-embedding)
                                                     and in the Destileria / Knowledge state files
                  py app\\move_pc.py --fix-paths --dry-run      show what would change, change nothing
                  py app\\move_pc.py --undo-paths     puts everything back as it was before --fix-paths
                  py app\\move_pc.py --jan-config     Jan's MCP servers with THIS computer's paths (--jan-write: into Jan)

Nothing is deleted. The RAG database keeps its previous version (LanceDB), JSON files are backed up to Logs\\move_backup\\.
"""
from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    with contextlib.suppress(Exception):
        _s.reconfigure(encoding="utf-8", errors="replace")

APP = Path(__file__).resolve().parent
ROOT = APP.parent if APP.name.lower() == "app" else APP
DOCS = ROOT / "Documents"
RAG_DB = Path(os.environ.get("RAG_DB_PATH") or ROOT / "RAG_DB")
MODELS = ROOT / "Models"
REPORTS = ROOT / "Reports"
LOGS = ROOT / "Logs"
INFO = ROOT / "MOVE_INFO.json"
UNDO = LOGS / "move_undo.json"
RELOCATE = APP / "reranker" / "relocate_db.mjs"
DATA_DIRS = ("Input_Books", "Input_Done", "Documents", "RAG_DB", "Models", "app")
# small state files that may hold the full old path (books themselves are never touched)
STATE_GLOBS = ("Documents/_Knowledge/**/*.json", "Documents/_Znanje/**/*.json",
               "Documents/_Destileria/**/*.json", "app/panel_settings.json")
WIN = sys.platform == "win32"
SKIP = {"__pycache__", "window_profile", "node_modules"}      # not copied (robocopy /XD)


def say(t: str = "") -> None:
    print(t, flush=True)


# ---------------------------------------------------------------------------
#  Small helpers
# ---------------------------------------------------------------------------
def _run(cmd, timeout=60, env=None):
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if WIN else {}
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL, env=env, **kw)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:                                  # not installed, timeout …
        return 1, "", f"{type(e).__name__}: {e}"


def find_npx() -> str | None:
    if os.environ.get("RAG_NPX") and Path(os.environ["RAG_NPX"]).exists():
        return os.environ["RAG_NPX"]
    f = shutil.which("npx")
    if f:
        return f
    home = Path.home()
    cands = [Path(r"C:\Program Files\nodejs\npx.cmd"), home / "nodejs" / "npx.cmd", APP / "nodejs" / "npx.cmd"]
    for r in (home / "nodejs", APP / "nodejs", ROOT / "nodejs"):
        with contextlib.suppress(Exception):
            cands += sorted(r.glob("node-v*/npx.cmd"), reverse=True)
    return next((str(c) for c in cands if c.exists()), None)


def find_node() -> str | None:
    npx = find_npx()
    if npx:
        for n in ("node.exe", "node"):
            p = Path(npx).parent / n
            if p.exists():
                return str(p)
    return shutil.which("node")


def node_env() -> dict:
    env = dict(os.environ)
    node = find_node()
    if node:
        env["PATH"] = str(Path(node).parent) + os.pathsep + env.get("PATH", "")
    return env


def db_call(*args: str, timeout=600) -> dict:
    """Run relocate_db.mjs; returns its JSON or raises with the error text."""
    node = find_node()
    if not node:
        raise RuntimeError("Node.js not found – install Node.js LTS first (GUIDE 2.3)")
    code, out, err = _run([node, str(RELOCATE), "--db", str(RAG_DB), *args], timeout=timeout, env=node_env())
    if code != 0:
        raise RuntimeError(err.splitlines()[-1] if err else f"exit {code}")
    return json.loads(out[out.index("{"):])


def _norm(p: str) -> str:
    return re.sub(r"[\\/]+", "/", str(p)).rstrip("/").lower()


def guess_old_root(paths: list[str], current: Path = ROOT) -> str | None:
    """The folder that held Documents\\ on the old computer, from the paths stored in the database."""
    cur = _norm(str(current))
    roots = Counter()
    for p in paths:
        if _norm(p).startswith(cur + "/"):
            continue
        m = re.match(r"(.+?)[\\/]+(Documents|Dokumenti)[\\/]", p, re.I)
        if m:
            roots[m.group(1)] += 1
    return roots.most_common(1)[0][0] if roots else None


def count_files(d: Path) -> tuple[int, int]:
    n = size = 0
    if d.exists():
        for f in d.rglob("*"):
            if SKIP & set(f.parts):
                continue
            with contextlib.suppress(Exception):
                if f.is_file():
                    n += 1
                    size += f.stat().st_size
    return n, size


def gb(b: int) -> str:
    return f"{b / 1e9:.1f} GB"


# ---------------------------------------------------------------------------
#  --prepare (old computer)
# ---------------------------------------------------------------------------
def prepare() -> int:
    say(f"Preparing {ROOT} for moving …")
    info = {"root": str(ROOT), "computer": platform.node(), "user": getpass.getuser(),
            "date": datetime.now().isoformat(timespec="seconds"), "python": platform.python_version(),
            "jan_api_url": os.environ.get("JAN_API_URL", ""), "jan_model": os.environ.get("JAN_MODEL", ""),
            "folders": {}}
    total = 0
    for d in DATA_DIRS:
        n, s = count_files(ROOT / d)
        info["folders"][d] = {"files": n, "bytes": s}
        total += s
        say(f"  {d:12} {n:7} files  {gb(s):>8}")
    with contextlib.suppress(Exception):
        info["rag_model"] = json.loads((RAG_DB / "_model.json").read_text(encoding="utf-8"))
    try:
        r = db_call("--paths")
        info["rag_db"] = {"chunks": r["rows"], "files": len(r["files"]), "version": r["version"]}
        say(f"  RAG database: {len(r['files'])} books, {r['rows']} chunks")
    except Exception as e:
        say(f"  RAG database not read ({e}) – the move still works, --fix-paths finds the old path by itself")
    jp = jan_config_path()
    if jp:
        try:
            masked, secrets = mask_secrets(json.loads(jp.read_text(encoding="utf-8")))
            JAN_SAVED.parent.mkdir(parents=True, exist_ok=True)
            JAN_SAVED.write_text(json.dumps(masked, ensure_ascii=False, indent=1), encoding="utf-8")
            info["jan"] = {"servers": sorted(masked.get("mcpServers", {})), "hidden_keys": secrets}
            say(f"  Jan MCP settings: {len(masked.get('mcpServers', {}))} servers saved to Backup\\jan\\"
                + (f" (keys NOT copied: {', '.join(secrets)})" if secrets else ""))
        except Exception as e:
            say(f"  Jan MCP settings not saved: {e}")
    else:
        say("  Jan MCP settings: not found on this computer")
    INFO.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    need = total * 1.1 / 1e9
    REPORTS.mkdir(exist_ok=True)
    rep = REPORTS / "move_prepare.md"
    rep.write_text(f"""# Moving LocalRAG to another computer

Prepared {info['date']} on **{info['computer']}**. Folder: `{ROOT}` – about **{gb(total)}** (USB stick: at least {need:.0f} GB, exFAT or NTFS).

## 1. Old computer
1. Close Jan and stop any job in the panel.
2. Plug in the USB stick, look up its letter (e.g. `E:`), then in PowerShell:
   ```
   robocopy "{ROOT}" "E:\\MCP" /E /R:1 /W:1 /XD __pycache__ window_profile
   ```
   (`Logs` and `Reports` may be left out with `/XD Logs Reports` – they are only history.)

## 2. New computer – install the tools (once)
| Tool | Version | Why |
|---|---|---|
| Python | **3.12 or 3.13** (not 3.15 – no onnxruntime yet), tick *Add to PATH* | all scripts |
| Node.js | LTS (22 or 24) | RAG database (mcp-local-rag), local reranker |
| Tesseract OCR | 5.x, default folder | scanned books |
| Jan | latest | chat with the books |
| NVIDIA driver | latest | only for a local LLM (16 GB VRAM: e.g. a 14B model in Q4) |
| Docker Desktop | optional | safe code tests |

## 3. New computer – copy and start
1. Copy `E:\\MCP` to **`{ROOT}`** if you can (then nothing else is needed for the database).
   Another place is fine too, e.g. `C:\\LocalRAG`.
2. `powershell -ExecutionPolicy Bypass -File <folder>\\app\\install.ps1`
3. `py <folder>\\app\\move_pc.py --check` – or panel step 8 → *Check this computer after moving*.
4. Only if the report says so: panel step 8 → *Fix paths after moving* (seconds, nothing is rebuilt).
5. Jan: close it, then panel step 8 → *Make Jan MCP settings for this computer* → *Write the Jan MCP settings*.
   Your Jan servers come back with this computer's paths; keys are not copied (LLM key: `setx JAN_API_KEY …`).

Nothing is converted, cleaned, embedded or distilled again.
""", encoding="utf-8")
    say(f"\n✅ Written: {INFO.name} and Reports\\{rep.name}")
    say(f"   Copy:  robocopy \"{ROOT}\" \"E:\\MCP\" /E /R:1 /W:1 /XD __pycache__ window_profile")
    say(f"   Needs about {gb(total)} on the USB stick.")
    return 0


# ---------------------------------------------------------------------------
#  --check (new computer)
# ---------------------------------------------------------------------------
def check() -> int:
    rows: list[tuple[str, str, str]] = []          # (status, what, detail)
    ok = lambda w, d="": rows.append(("✅", w, d))       # noqa: E731
    warn = lambda w, d="": rows.append(("⚠️", w, d))     # noqa: E731
    bad = lambda w, d="": rows.append(("❌", w, d))      # noqa: E731
    todo: list[str] = []

    info = {}
    if INFO.exists():
        with contextlib.suppress(Exception):
            info = json.loads(INFO.read_text(encoding="utf-8"))
    say(f"Checking {ROOT} on {platform.node()} …")

    v = sys.version_info
    if (3, 10) <= v[:2] < (3, 15):
        ok("Python", platform.python_version())
    elif v[:2] >= (3, 15):
        warn("Python", f"{platform.python_version()} – works, but the local reranker then needs Node.js; 3.12/3.13 is safer")
    else:
        bad("Python", f"{platform.python_version()} – too old, install 3.12 or 3.13")
        todo.append("Install Python 3.12 or 3.13 (python.org, tick 'Add to PATH').")
    mods = {"mcp": "mcp", "pymupdf": "pymupdf", "ebooklib": "ebooklib", "bs4": "beautifulsoup4", "markdownify": "markdownify",
            "PIL": "Pillow", "pytesseract": "pytesseract", "black": "black", "genanki": "genanki", "pygments": "pygments",
            "ftfy": "ftfy"}
    if v[:2] < (3, 15):
        mods.update({"onnxruntime": "onnxruntime", "tokenizers": "tokenizers"})
    missing = []
    for m, pkg in mods.items():
        try:
            __import__(m)
        except Exception:
            missing.append(pkg)
    if missing:
        bad("Python packages", "missing: " + ", ".join(missing))
        todo.append("Run app\\install.ps1 (or: py -m pip install -r app\\requirements.txt).")
    else:
        ok("Python packages", "all there")

    node = find_node()
    if node:
        _, ver, _ = _run([node, "--version"])
        ok("Node.js", f"{ver} ({node})")
    else:
        bad("Node.js", "not found – needed for the RAG database")
        todo.append("Install Node.js LTS from nodejs.org.")
    tess = os.environ.get("TESSERACT_CMD") or (r"C:\Program Files\Tesseract-OCR\tesseract.exe" if WIN else shutil.which("tesseract"))
    (ok if tess and Path(tess).exists() else warn)("Tesseract OCR", tess if tess and Path(tess).exists()
                                                    else "not found – only needed for scanned books")
    code, out, _ = _run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"])
    if code == 0 and out:
        ok("NVIDIA GPU", out.splitlines()[0])
        if os.environ.get("RAG_DEVICE", "cpu") != "dml":
            todo.append("Strong GPU found: panel step 4 → 'Speed test on the GPU'; if it is faster than the CPU test, "
                        "⚙ Settings → Embedding runs on → GPU (new books are then embedded on the graphics card).")
    else:
        warn("NVIDIA GPU", "not seen (nvidia-smi) – not needed; only for a local LLM")
    (ok if shutil.which("docker") else warn)("Docker", "installed" if shutil.which("docker") else "not installed (optional)")

    for d in DATA_DIRS:
        n, s = count_files(ROOT / d)
        was = (info.get("folders") or {}).get(d)
        if not (ROOT / d).exists():
            (warn if d == "Input_Books" else bad)(f"Folder {d}", "missing")
            if d != "Input_Books":
                todo.append(f"Copy the folder {d} from the USB stick.")
        elif was and n < was["files"] * 0.99:
            bad(f"Folder {d}", f"{n} files – on the old computer {was['files']}: the copy is incomplete")
            todo.append(f"Copy {d} again (robocopy … /E) – files are missing.")
        else:
            ok(f"Folder {d}", f"{n} files, {gb(s)}" + (" (same as before)" if was and n >= was["files"] else ""))
    hub = MODELS / "Xenova" / "multilingual-e5-large"
    (ok if hub.exists() else warn)("Search model (e5-large)", "in Models" if hub.exists() else "not in Models – downloads itself once (~0.6 GB)")

    old = None
    if RAG_DB.exists() and node:
        try:
            r = db_call("--paths")
            files = r["files"]
            inside = [p for p in files if _norm(p).startswith(_norm(str(ROOT)) + "/")]
            old = guess_old_root(files) or (info.get("root") if _norm(info.get("root", "")) != _norm(str(ROOT)) else None)
            if files and len(inside) == len(files):
                ok("RAG database paths", f"{len(files)} books, all point into this folder – nothing to fix")
            elif old:
                bad("RAG database paths", f"{len(files) - len(inside)} of {len(files)} books still point to {old}")
                todo.append("Panel step 8 → 'Fix paths after moving' (or: py app\\move_pc.py --fix-paths). Seconds, nothing is rebuilt.")
            else:
                warn("RAG database paths", f"{len(inside)} of {len(files)} books inside this folder")
        except Exception as e:
            warn("RAG database", f"could not read it: {e}")
    elif not RAG_DB.exists():
        bad("RAG database", "RAG_DB is missing")

    url = os.environ.get("JAN_API_URL", "")
    (ok if url else warn)("LLM server (JAN_API_URL)", url or "not set – install.ps1 sets it")
    (ok if os.environ.get("JAN_API_KEY") else warn)("LLM key (JAN_API_KEY)", "set (not shown)" if os.environ.get("JAN_API_KEY")
                                                     else "not set – only needed if the server asks for a key")
    if info.get("jan_api_url") and url and info["jan_api_url"] != url:
        warn("LLM server", f"old computer used {info['jan_api_url']}")

    jp = jan_config_path()
    if jp:
        try:
            cur = json.loads(jp.read_text(encoding="utf-8")).get("mcpServers", {})
            roles = {_role(v): v for v in cur.values() if _role(v)}
            stale = [r for r, v in roles.items() if _norm(str(ROOT)) not in _norm(json.dumps(v))]
            if len(roles) == 4 and not stale:
                ok("Jan MCP servers", "books, knowledge, local-rag, filesystem point into this folder")
            else:
                bad("Jan MCP servers", "missing: " + ", ".join(sorted({"books", "knowledge", "local-rag", "filesystem"} - set(roles)))
                    + ("; old paths: " + ", ".join(stale) if stale else ""))
                todo.append("Close Jan, then panel step 8 → 'Make Jan MCP settings for this computer' and 'Write the Jan MCP settings'.")
        except Exception as e:
            warn("Jan MCP servers", f"could not read {jp}: {e}")
    else:
        warn("Jan", "settings not found – install Jan and start it once" + (" (the old servers are saved in Backup\\jan)" if JAN_SAVED.exists() else ""))
    REPORTS.mkdir(exist_ok=True)
    lines = [f"# Check after moving – {platform.node()}", "", f"Folder: `{ROOT}`"
             + (f" · moved from `{info.get('root')}` on {info.get('computer')}" if info else ""), "",
             "| | What | Detail |", "|---|---|---|"] + [f"| {a} | {b} | {c} |" for a, b, c in rows]
    lines += ["", "## To do", ""] + ([f"{i}. {t}" for i, t in enumerate(todo, 1)] or ["Nothing – everything is ready."])
    lines += ["", "Jan: enter the servers exactly as `app\\install.ps1` printed them (paths of THIS computer).",
              "What this computer can run (GPU, Docling …): panel step 8 → 'What can this computer run?'."]
    (REPORTS / "move_check.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for a, b, c in rows:
        say(f"  {a} {b:28} {c}")
    say("\nTo do:" if todo else "\n✅ Nothing to do – everything is ready.")
    for i, t in enumerate(todo, 1):
        say(f"  {i}. {t}")
    say("Report: Reports\\move_check.md")
    return 0


# ---------------------------------------------------------------------------
#  Jan MCP settings (they live in %APPDATA%\\Jan\\data\\mcp_config.json – NOT in the MCP folder)
# ---------------------------------------------------------------------------
JAN_SAVED = ROOT / "Backup" / "jan" / "mcp_config.json"          # copy made by --prepare, keys hidden
JAN_NEW = REPORTS / "jan_mcp_config.json"
HIDDEN = "<ENTER YOUR KEY>"
_SECRET_NAME = re.compile(r"key|token|secret|password|auth|bearer", re.I)


def jan_config_path() -> Path | None:
    for base in (os.environ.get("APPDATA"), str(Path.home() / "AppData" / "Roaming")):
        if base:
            p = Path(base) / "Jan" / "data" / "mcp_config.json"
            if p.exists():
                return p
    return None


def mask_secrets(cfg: dict) -> tuple[dict, list]:
    """Same config with every key/token value replaced by a placeholder – nothing secret goes onto the USB stick."""
    found = []
    out = json.loads(json.dumps(cfg))
    for name, srv in (out.get("mcpServers") or {}).items():
        env = srv.get("env") or {}
        for k, v in list(env.items()):
            if _SECRET_NAME.search(k) and v:
                env[k] = HIDDEN
                found.append(f"{name}: {k}")
    return out, found


def _role(srv: dict) -> str:
    """Which LocalRAG server this entry is (whatever the user named it)."""
    a = " ".join(str(x) for x in [srv.get("command", "")] + list(srv.get("args") or []))
    if "books_mcp_server.py" in a:
        return "books"
    if "knowledge_mcp_server.py" in a:
        return "knowledge"
    if "mcp-local-rag" in a:
        return "local-rag"
    if "server-filesystem" in a and re.search(r"[\\/](Documents|Dokumenti)\b", a):
        return "filesystem"
    return ""


def _model() -> dict:
    m = {"MODEL_NAME": "Xenova/multilingual-e5-large", "RAG_DTYPE": "q8"}
    with contextlib.suppress(Exception):
        j = json.loads((RAG_DB / "_model.json").read_text(encoding="utf-8"))
        m.update({k: j[k] for k in m if j.get(k)})
    return m


def localrag_servers(old: dict) -> dict:
    """The four LocalRAG servers with the paths of THIS computer; extra settings of the old entries are kept."""
    py = sys.executable
    if py.lower().endswith("pythonw.exe"):
        py = py[:-5] + ".exe"
    npx = find_npx() or "npx"
    llm = {k: os.environ[k] for k in ("JAN_API_URL", "JAN_MODEL") if os.environ.get(k)}
    docs = str(ROOT / "Documents")
    m = _model()
    new = {
        "books": {"command": py, "args": [str(APP / "books_mcp_server.py")], "env": dict(llm)},
        "knowledge": {"command": py, "args": [str(APP / "knowledge_mcp_server.py")], "env": dict(llm)},
        "local-rag": {"command": npx, "args": ["-y", "mcp-local-rag@0.23.5"],
                      "env": {"BASE_DIR": docs, "DB_PATH": str(RAG_DB), "CACHE_DIR": str(MODELS),
                              "MODEL_NAME": m["MODEL_NAME"], "RAG_DTYPE": m["RAG_DTYPE"],
                              "RAG_HYBRID_WEIGHT": "0.6",
                              "RAG_RERANK_CMD": f"{py} {APP / 'rerank.py'} --query {{query}} --top {{top}}",
                              "RAG_RERANK_TIMEOUT_MS": "30000", **llm}},
        "filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", docs], "env": {}},
    }
    if os.environ.get("RAG_DEVICE") == "dml":
        new["local-rag"]["env"]["RAG_DEVICE"] = "dml"
    for role, srv in new.items():
        o = old.get(role) or {}
        oenv = o.get("env") or {}
        keep = {k: v for k, v in oenv.items() if k not in srv["env"] and v != HIDDEN
                and not re.search(r"[A-Za-z]:\\|/", str(v))}
        if role == "local-rag":                       # your tuned values win over the defaults
            for k in ("RAG_HYBRID_WEIGHT", "RAG_RERANK_TIMEOUT_MS", "RAG_DEVICE"):
                if oenv.get(k):
                    srv["env"][k] = oenv[k]
        for k in ("JAN_API_URL", "JAN_MODEL"):
            if k not in srv["env"] and oenv.get(k):
                srv["env"][k] = oenv[k]
        srv["env"].update(keep)
        srv["type"] = "stdio"
        srv["active"] = o.get("active", True)
    return new


def build_jan_config(current: dict | None, saved: dict | None) -> tuple[dict, list]:
    """This computer's Jan config + the servers from the old computer + LocalRAG servers with new paths."""
    notes = []
    cfg = json.loads(json.dumps(current or {"mcpServers": {}}))
    cfg.setdefault("mcpServers", {})
    if saved and not cfg.get("mcpSettings") and saved.get("mcpSettings"):
        cfg["mcpSettings"] = saved["mcpSettings"]
    names = {}                                        # role -> name used in Jan (current first, then old)
    old_by_role = {}
    for src in (saved or {}).get("mcpServers", {}), cfg["mcpServers"]:
        for n, srv in src.items():
            r = _role(srv)
            if r:
                names[r] = n
                old_by_role[r] = srv
    for n, srv in ((saved or {}).get("mcpServers") or {}).items():    # other servers of the old computer
        if _role(srv) or n in cfg["mcpServers"]:
            continue
        srv = json.loads(json.dumps(srv))
        need = [k for k, v in (srv.get("env") or {}).items() if v == HIDDEN]
        if need:
            srv["active"] = False
            notes.append(f"'{n}' needs {', '.join(need)} – enter it in Jan, then switch the server on")
        cfg["mcpServers"][n] = srv
        notes.append(f"'{n}' taken over from the old computer")
    for role, srv in localrag_servers(old_by_role).items():
        n = names.get(role, role)
        changed = cfg["mcpServers"].get(n) != srv
        cfg["mcpServers"][n] = {**(cfg["mcpServers"].get(n) or {}), **srv}
        if changed:
            notes.append(f"'{n}': paths of this computer ({srv['command']})")
    if not os.environ.get("JAN_API_KEY"):
        notes.append("JAN_API_KEY is not set – if the LLM server needs a key: setx JAN_API_KEY <key>, then restart Jan")
    return cfg, notes


def jan_config(write: bool) -> int:
    cur_p = jan_config_path()
    current = saved = None
    with contextlib.suppress(Exception):
        current = json.loads(cur_p.read_text(encoding="utf-8")) if cur_p else None
    with contextlib.suppress(Exception):
        saved = json.loads(JAN_SAVED.read_text(encoding="utf-8")) if JAN_SAVED.exists() else None
    cfg, notes = build_jan_config(current, saved)
    REPORTS.mkdir(exist_ok=True)
    JAN_NEW.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    say(f"Jan settings on this computer: {cur_p or 'not found (Jan not installed or never started)'}")
    say(f"Saved from the old computer:   {JAN_SAVED if saved else 'none'}")
    say(f"\n✅ New settings: {JAN_NEW.relative_to(ROOT)}  ({len(cfg['mcpServers'])} servers)")
    for t in notes:
        say(f"   • {t}")
    if not write:
        say("\nTo put them into Jan: close Jan, then panel step 8 → 'Write the Jan MCP settings' (or --jan-write).")
        return 0
    if not cur_p:
        say("❌ Jan's settings file not found – start Jan once, close it, then run this again.")
        return 1
    if WIN:
        _, out, _ = _run(["tasklist", "/FI", "IMAGENAME eq Jan.exe", "/NH"])
        if "jan.exe" in out.lower():
            say("❌ Jan is running – close it first (it would overwrite the file when it quits).")
            return 1
    bk = cur_p.with_name(f"mcp_config.before_localrag_{datetime.now():%Y%m%d_%H%M%S}.json")
    shutil.copy2(cur_p, bk)
    cur_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    say(f"\n✅ Written into Jan: {cur_p}\n   Previous version: {bk.name} (same folder)\n   Start Jan – the servers should turn green.")
    return 0


# ---------------------------------------------------------------------------
#  --fix-paths / --undo-paths
# ---------------------------------------------------------------------------
def _variants(old: str) -> list[str]:
    """How the old root can appear inside a JSON file: raw, JSON-escaped, forward slashes."""
    raw = old.rstrip("\\/")
    return list(dict.fromkeys([raw.replace("\\", "\\\\"), raw.replace("\\", "/"), raw]))


def fix_json(old: str, new: str, backup: Path, dry: bool) -> int:
    new = new.rstrip("\\/")
    rep = {v: (new.replace("\\", "\\\\") if "\\\\" in v else new.replace("\\", "/") if "/" in v and "\\" not in v else new)
           for v in _variants(old)}
    changed = 0
    for g in STATE_GLOBS:
        for f in ROOT.glob(g):
            try:
                t = f.read_text(encoding="utf-8")
            except Exception:
                continue
            n = t
            for a, b in rep.items():
                n = re.sub(re.escape(a), lambda _m, b=b: b, n, flags=re.I)
            if n == t:
                continue
            changed += 1
            if dry:
                continue
            dst = backup / f.relative_to(ROOT)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
            f.write_text(n, encoding="utf-8")
    return changed


def fix_paths(old: str | None, dry: bool) -> int:
    if not RAG_DB.exists():
        say(f"❌ RAG database not found: {RAG_DB}")
        return 1
    try:
        r = db_call("--paths")
    except Exception as e:
        say(f"❌ {e}")
        return 1
    info = {}
    with contextlib.suppress(Exception):
        info = json.loads(INFO.read_text(encoding="utf-8"))
    old = old or guess_old_root(r["files"]) or info.get("root")
    if not old or _norm(old) == _norm(str(ROOT)):
        say(f"✅ All {len(r['files'])} books already point into {ROOT} – nothing to fix.")
        return 0
    say(f"Old folder: {old}\nNew folder: {ROOT}\n")
    try:
        d = db_call("--from", old, "--to", str(ROOT), "--dry-run")
    except Exception as e:
        say(f"❌ {e}")
        return 1
    say(f"RAG database: {d['files']} books ({d['chunks']} chunks) will point to the new folder.")
    if d["missingCount"]:
        say(f"⚠ {d['missingCount']} of them are not in the new folder (copy incomplete, or deleted earlier), e.g.:")
        for m in d["missing"][:5]:
            say(f"   {m}")
        say("  They are still moved (harmless); 'Build the RAG database' later adds whatever is new.")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = LOGS / "move_backup" / stamp
    nj = fix_json(old, str(ROOT), backup, dry=True)
    say(f"State files (Destileria, Knowledge, panel): {nj} contain the old path.")
    if dry:
        say("\n(dry run – nothing changed)")
        return 0
    if not d["files"] and not nj:
        say("Nothing to change.")
        return 0
    say("\nChanging …")
    res = db_call("--from", old, "--to", str(ROOT), timeout=1800) if d["files"] else {"before": r["version"], "after": r["version"]}
    nj = fix_json(old, str(ROOT), backup, dry=False)
    LOGS.mkdir(exist_ok=True)
    UNDO.write_text(json.dumps({"date": stamp, "old": old, "new": str(ROOT), "db_version_before": res["before"],
                                "db_version_after": res["after"], "backup": str(backup) if nj else ""}, indent=1),
                    encoding="utf-8")
    say(f"✅ RAG database: {d['files']} books now point to {ROOT} (version {res['before']} → {res['after']}).")
    say(f"✅ State files changed: {nj}" + (f" (originals in Logs\\move_backup\\{stamp})" if nj else ""))
    say("   Undo: py app\\move_pc.py --undo-paths")
    say("   Jan: the Local-Rag server needs BASE_DIR / DB_PATH / CACHE_DIR of THIS folder (install.ps1 prints them).")
    return 0


def undo_paths() -> int:
    if not UNDO.exists():
        say("Nothing to undo (Logs\\move_undo.json does not exist).")
        return 1
    u = json.loads(UNDO.read_text(encoding="utf-8"))
    if u.get("db_version_before") != u.get("db_version_after"):
        r = db_call("--undo", str(u["db_version_before"]))
        say(f"✅ RAG database back to version {r['restored']} (paths of {u['old']}).")
    b = Path(u.get("backup") or "")
    if u.get("backup") and b.exists():
        n = 0
        for f in b.rglob("*"):
            if f.is_file():
                shutil.copy2(f, ROOT / f.relative_to(b))
                n += 1
        say(f"✅ {n} state files restored from {b}")
    UNDO.rename(UNDO.with_name(f"move_undo_done_{u['date']}.json"))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--prepare", action="store_true", help="old computer: write MOVE_INFO.json and the copy instructions")
    g.add_argument("--check", action="store_true", help="new computer: what is ready, what is missing (default)")
    g.add_argument("--fix-paths", action="store_true", help="new computer, different folder: rewrite paths in the RAG database")
    g.add_argument("--undo-paths", action="store_true", help="undo the last --fix-paths")
    g.add_argument("--jan-config", action="store_true", help="make Jan's MCP settings for this computer (Reports\\jan_mcp_config.json)")
    g.add_argument("--jan-write", action="store_true", help="the same, and write them into Jan (Jan must be closed; old file kept)")
    ap.add_argument("--from", dest="old", help="old MCP folder (found automatically if not given)")
    ap.add_argument("--dry-run", action="store_true", help="with --fix-paths: only show what would change")
    a = ap.parse_args()
    if a.prepare:
        return prepare()
    if a.fix_paths:
        return fix_paths(a.old, a.dry_run)
    if a.undo_paths:
        return undo_paths()
    if a.jan_config or a.jan_write:
        return jan_config(a.jan_write)
    return check()


if __name__ == "__main__":
    sys.exit(main())
