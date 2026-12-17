#!/usr/bin/env python3
"""
components.py – everything LocalRAG needs, inside the MCP folder (MCP\\runtime). Nothing is installed into Windows.

  py app\\components.py status                 JSON: what is there, what is missing
  py app\\components.py install core           Python, Python packages, Node.js, Node packages, Tesseract
  py app\\components.py install <name> [...]   one part: python · packages · node · npm · tesseract · reranker · docling

The first start on a computer without Python: double-click Setup_LocalRAG.bat (it fetches uv + Python, then runs this).
After that the whole MCP folder can be copied anywhere – the runtime goes along.
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools → environment

import contextlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    with contextlib.suppress(Exception):
        _s.reconfigure(encoding="utf-8", errors="replace")

APP = config.APP
ROOT = config.ROOT
RT = config.RUNTIME
DL = RT / "_downloads"
WIN = sys.platform == "win32"
PY_VERSION = os.environ.get("LOCALRAG_PY_VERSION", "3.12")
NPM_PACKAGES = ["mcp-local-rag@0.23.5", "@modelcontextprotocol/server-filesystem"]
TESS_LANGS = ["eng", "srp", "srp_latn", "hrv", "deu"]
UA = {"User-Agent": "LocalRAG-components"}


def say(t: str = "") -> None:
    print(t, flush=True)


def run(cmd, **kw) -> int:
    say("   $ " + " ".join(str(c) for c in cmd))
    flags = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if WIN else {}
    return subprocess.run([str(c) for c in cmd], **flags, **kw).returncode


def out(cmd, timeout=60) -> str:
    flags = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if WIN else {}
    try:
        r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL, **flags)
        return (r.stdout or r.stderr or "").strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def download(url: str, name: str = "") -> Path:
    DL.mkdir(parents=True, exist_ok=True)
    dst = DL / (name or url.rstrip("/").split("/")[-1].split("?")[0])
    say(f"   ⬇ {url}")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        total = int(r.headers.get("Content-Length") or 0)
        got, last, t0 = 0, -1, time.time()
        tmp = dst.with_suffix(dst.suffix + ".part")
        with open(tmp, "wb") as f:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
                got += len(b)
                pct = int(got * 100 / total) if total else -1
                if pct >= 0 and pct // 10 != last // 10:
                    last = pct
                    say(f"     {pct:3d}%  {got / 1e6:.0f} / {total / 1e6:.0f} MB  ({got / 1e6 / max(0.1, time.time() - t0):.1f} MB/s)")
        tmp.replace(dst)
    return dst


def json_url(url: str):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def replace_dir(new: Path, final: Path) -> None:
    """Put a freshly unpacked folder in place; the old one is moved aside first (a running node.exe may lock it)."""
    if final.exists():
        old = final.with_name(f"{final.name}_old_{int(time.time())}")
        final.rename(old)
        shutil.rmtree(old, ignore_errors=True)
    shutil.move(str(new), str(final))


def arch() -> str:
    m = platform.machine().lower()
    return "arm64" if m in ("arm64", "aarch64") else "x64"


# ---------------------------------------------------------------------------
#  Python (uv + python-build-standalone: a complete, relocatable Python)
# ---------------------------------------------------------------------------
def uv_exe() -> Path | None:
    for p in (RT / "uv" / ("uv.exe" if WIN else "uv"),):
        if p.exists():
            return p
    w = shutil.which("uv")
    return Path(w) if w else None


def install_uv() -> Path:
    if uv_exe() and (RT / "uv").exists():
        return uv_exe()
    a = "aarch64" if arch() == "arm64" else "x86_64"
    name = f"uv-{a}-pc-windows-msvc.zip" if WIN else f"uv-{a}-unknown-linux-gnu.tar.gz"
    f = download(f"https://github.com/astral-sh/uv/releases/latest/download/{name}")
    tmp = Path(tempfile.mkdtemp(dir=RT))
    if f.suffix == ".zip":
        zipfile.ZipFile(f).extractall(tmp)
    else:
        tarfile.open(f).extractall(tmp, filter="data")
    exe = next(tmp.rglob("uv.exe" if WIN else "uv"))
    (RT / "uv").mkdir(parents=True, exist_ok=True)
    shutil.copy2(exe, RT / "uv" / exe.name)
    shutil.rmtree(tmp, ignore_errors=True)
    return RT / "uv" / exe.name


def install_python() -> bool:
    if config.runtime_python():
        say(f"✅ Python already in the folder: {config.runtime_python()}")
        return True
    uv = install_uv()
    env = dict(os.environ, UV_PYTHON_INSTALL_DIR=str(RT / "python"), UV_CACHE_DIR=str(RT / "uv" / "cache"))
    if run([uv, "python", "install", PY_VERSION, "--install-dir", RT / "python", "--no-bin"], env=env) != 0:
        say("❌ Python could not be installed")
        return False
    say(f"✅ Python {PY_VERSION}: {config.runtime_python()}")
    return True


# ---------------------------------------------------------------------------
#  Python packages
# ---------------------------------------------------------------------------
CHECK_MODULES = ["mcp", "pymupdf", "ebooklib", "bs4", "markdownify", "PIL", "pytesseract", "black", "genanki",
                 "pygments", "ftfy", "onnxruntime", "tokenizers"]


def packages_missing(py: str) -> list:
    code = ("import importlib.util,json;print(json.dumps([m for m in %r if importlib.util.find_spec(m) is None]))"
            % CHECK_MODULES)
    o = out([py, "-c", code], 60)
    with contextlib.suppress(Exception):
        return json.loads(o.splitlines()[-1])
    return list(CHECK_MODULES)


def install_packages() -> bool:
    py = str(config.runtime_python() or sys.executable)
    req = APP / "requirements.txt"
    uv = uv_exe()
    if uv:
        env = dict(os.environ, UV_CACHE_DIR=str(RT / "uv" / "cache"))
        code = run([uv, "pip", "install", "--python", py, "--break-system-packages", "-r", req], env=env)
    else:
        run([py, "-m", "ensurepip", "--upgrade"])
        code = run([py, "-m", "pip", "install", "--upgrade", "--break-system-packages", "-r", req])
    miss = packages_missing(py)
    if code != 0 or miss:
        say(f"❌ Python packages missing: {', '.join(miss) or '?'}")
        return False
    say("✅ Python packages installed")
    return True


# ---------------------------------------------------------------------------
#  Node.js (official ZIP, latest LTS)
# ---------------------------------------------------------------------------
def install_node() -> bool:
    idx = json_url("https://nodejs.org/dist/index.json")
    rel = next(r for r in idx if r.get("lts"))
    v = rel["version"]
    plat = f"win-{arch()}" if WIN else f"linux-{arch()}"
    ext = "zip" if WIN else "tar.xz"
    cur = config.runtime_node_dir()
    if cur and out([cur / ("node.exe" if WIN else "node"), "--version"]) == v:
        say(f"✅ Node.js {v} (LTS) already in the folder")
        return True
    f = download(f"https://nodejs.org/dist/{v}/node-{v}-{plat}.{ext}")
    tmp = Path(tempfile.mkdtemp(dir=RT))
    if ext == "zip":
        zipfile.ZipFile(f).extractall(tmp)
    else:
        tarfile.open(f).extractall(tmp, filter="data")
    inner = next(tmp.iterdir())
    replace_dir(inner, RT / "node")
    shutil.rmtree(tmp, ignore_errors=True)
    config.apply()
    say(f"✅ Node.js {v} (LTS): {RT / 'node'}")
    return True


def install_npm() -> bool:
    """mcp-local-rag and the filesystem server into the npm cache inside the folder – later starts work offline."""
    npx = config.npx_cmd()
    if npx == "npx" and not shutil.which("npx"):
        say("❌ Node.js missing – install 'node' first")
        return False
    env = dict(os.environ, npm_config_prefer_offline="false")
    ok = True
    for pkg in NPM_PACKAGES:
        say(f"   {pkg} …")
        code = run([npx, "-y", "--package", pkg, "--", "node", "-e", "process.exit(0)"], env=env, cwd=RT)
        ok &= code == 0
    say("✅ Node packages ready (offline from now on)" if ok else "❌ a Node package failed – see above")
    return ok


def npm_ready() -> bool:
    cache = Path(os.environ.get("npm_config_cache", RT / "npm-cache")) / "_npx"
    return cache.exists() and any((d / "node_modules" / "mcp-local-rag").exists() for d in cache.iterdir())


# ---------------------------------------------------------------------------
#  Tesseract
# ---------------------------------------------------------------------------
def install_tesseract() -> bool:
    dst = RT / "tesseract"
    if not WIN:
        say("Tesseract: on Linux install it with the package manager (apt install tesseract-ocr).")
        return bool(shutil.which("tesseract"))
    if not (dst / "tesseract.exe").exists():
        sysdir = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR"
        if (sysdir / "tesseract.exe").exists():
            say(f"   copying the installed Tesseract from {sysdir}")
            shutil.copytree(sysdir, dst, dirs_exist_ok=True)
        else:
            rel = json_url("https://api.github.com/repos/UB-Mannheim/tesseract/releases/latest")
            asset = next(a for a in rel["assets"] if a["name"].endswith(".exe") and "w64" in a["name"])
            f = download(asset["browser_download_url"], asset["name"])
            say("   installing (Windows may ask for permission) …")
            if run([f, "/S", f"/D={dst}"]) != 0 or not (dst / "tesseract.exe").exists():
                say("❌ Tesseract installer failed")
                return False
    td = dst / "tessdata"
    td.mkdir(exist_ok=True)
    for lang in TESS_LANGS:
        if not (td / f"{lang}.traineddata").exists():
            with contextlib.suppress(Exception):
                f = download(f"https://github.com/tesseract-ocr/tessdata_fast/raw/main/{lang}.traineddata")
                shutil.move(str(f), td / f.name)
    config.apply()
    say(f"✅ Tesseract: {dst / 'tesseract.exe'} · languages: {', '.join(sorted(p.stem for p in td.glob('*.traineddata')))}")
    return True


# ---------------------------------------------------------------------------
#  Status
# ---------------------------------------------------------------------------
def status() -> list:
    env = config.env_for()
    py = env.get("LOCALRAG_PYTHON", sys.executable)
    rp = config.runtime_python()
    nd = config.runtime_node_dir()
    node_v = out([Path(env["LOCALRAG_NODE_DIR"]) / ("node.exe" if WIN else "node"), "--version"]) if env.get("LOCALRAG_NODE_DIR") else ""
    tess = env.get("TESSERACT_CMD", "")
    miss = packages_missing(py)
    models = Path(env.get("RAG_CACHE_DIR", ROOT / "Models"))
    rr = any(models.rglob("bge-reranker*")) if models.exists() else False
    e5 = (models / "Xenova" / "multilingual-e5-large").exists()
    docling = out([py, "-c", "import importlib.util;print(importlib.util.find_spec('docling') is not None)"]) == "True"
    size = 0
    with contextlib.suppress(Exception):
        size = sum(f.stat().st_size for f in RT.rglob("*") if f.is_file()) if RT.exists() else 0
    C = lambda i, n, ok, d, act="", need=True: {"id": i, "name": n, "ok": ok, "detail": d, "action": act, "required": need}  # noqa: E731
    return [
        C("python", "Python", bool(rp), f"{out([py, '--version'])} – " + ("in the folder" if rp else f"from Windows ({py}); "
          "download one into the folder so it moves along"), "comp_python"),
        C("packages", "Python packages", not miss, "all there" if not miss else "missing: " + ", ".join(miss), "comp_packages"),
        C("node", "Node.js", bool(nd), (f"{node_v} – in the folder" if nd else (f"{node_v} – from Windows" if node_v else "missing"))
          + " (RAG database, Node servers)", "comp_node"),
        C("npm", "Node packages (mcp-local-rag, filesystem)", npm_ready(), "ready, work offline" if npm_ready()
          else "not downloaded yet – first start would need the internet", "comp_npm"),
        C("tesseract", "Tesseract OCR", bool(tess) and Path(tess).exists(),
          (tess + (" (in the folder)" if str(RT) in tess else " (from Windows)")) if tess and Path(tess).exists() else "missing – only for scanned books",
          "comp_tesseract", need=False),
        C("e5", "Search model (multilingual-e5-large)", e5, "in Models" if e5 else "downloads itself on the first search (~0.6 GB)", "", False),
        C("reranker", "Local reranker model", rr, "in Models" if rr else "optional – better order of results", "rr_download", False),
        C("docling", "Docling PDF engine", docling, "installed" if docling else "optional – tables and scans (~3 GB)", "docling_install", False),
        C("docker", "Docker Desktop", bool(shutil.which("docker")), "installed" if shutil.which("docker")
          else "optional, installed separately – safe code tests", "", False),
        {"id": "_size", "name": "runtime folder", "ok": True, "detail": f"{size / 1e9:.1f} GB in {RT}", "action": "", "required": False},
    ]


STEPS = {"python": install_python, "packages": install_packages, "node": install_node, "npm": install_npm,
         "tesseract": install_tesseract}
CORE = ["python", "packages", "node", "npm", "tesseract"]


def main() -> int:
    a = sys.argv[1:]
    if not a or a[0] == "status":
        say(json.dumps(status(), ensure_ascii=False, indent=1))
        return 0
    if a[0] == "install":
        names = CORE if a[1:] in ([], ["core"]) else a[1:]
        RT.mkdir(parents=True, exist_ok=True)
        ok = True
        for n in names:
            if n not in STEPS:
                say(f"unknown part: {n} (choose from {', '.join(STEPS)})")
                return 2
            say(f"\n=== {n} ===")
            try:
                r = STEPS[n]()
            except Exception as e:
                say(f"❌ {n}: {type(e).__name__}: {e}")
                r = False
            ok &= bool(r)
            if n == "python" and r and config.runtime_python() and Path(sys.executable) != config.runtime_python():
                rest = [x for x in names[names.index(n) + 1:]]
                if rest:                              # continue with the new Python, so packages land there
                    say("\n→ continuing with the Python in the folder")
                    return subprocess.call([str(config.runtime_python()), __file__, "install", *rest])
        shutil.rmtree(DL, ignore_errors=True)
        say("\n✅ Done." if ok else "\n⚠ Some parts failed – see above. Try again: they continue where they stopped.")
        return 0 if ok else 1
    say(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
