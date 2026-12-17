#!/usr/bin/env python3
"""
hardware.py – what can this computer run? Looks at the CPU, RAM, graphics card(s), VRAM, disk and Python,
then says for every optional feature of LocalRAG: ✅ yes · 🟡 possible but slow · ❌ not here · 🟢 already on.

  py app\\hardware.py                    report → Reports\\hardware.md (+ hardware.json for the panel)
  py app\\hardware.py --install docling  installs the Docling PDF engine (PyTorch with CUDA on an NVIDIA card),
                                         only if the report says this computer can run it (--force to override)

Reads only; the --install step only runs pip.
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import contextlib
import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    with contextlib.suppress(Exception):
        _s.reconfigure(encoding="utf-8", errors="replace")

APP = Path(__file__).resolve().parent
ROOT = APP.parent if APP.name.lower() == "app" else APP
REPORTS = ROOT / "Reports"
OUT_JSON = REPORTS / "hardware.json"
WIN = sys.platform == "win32"
PY = sys.version_info[:2]


def say(t: str = "") -> None:
    print(t, flush=True)


def _run(cmd, timeout=30) -> str:
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if WIN else {}
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL, **kw)
        return (r.stdout or "").strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def _ps_json(script: str):
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script + " | ConvertTo-Json -Compress"], 40)
    with contextlib.suppress(Exception):
        j = json.loads(out)
        return j if isinstance(j, list) else [j]
    return []


# ---------------------------------------------------------------------------
#  Detection
# ---------------------------------------------------------------------------
def cpu() -> dict:
    d = {"name": platform.processor() or platform.machine(), "cores": None, "threads": os.cpu_count() or 1}
    if WIN:
        for c in _ps_json("Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors"):
            d = {"name": str(c.get("Name", "")).strip(), "cores": c.get("NumberOfCores"),
                 "threads": c.get("NumberOfLogicalProcessors") or d["threads"]}
            break
    else:
        with contextlib.suppress(Exception):
            t = Path("/proc/cpuinfo").read_text()
            m = re.search(r"model name\s*:\s*(.+)", t)
            d["name"] = m.group(1).strip() if m else d["name"]
            cores = {(a, b) for a, b in re.findall(r"physical id\s*:\s*(\d+)[\s\S]*?core id\s*:\s*(\d+)", t)}
            d["cores"] = len(cores) or None
    return d


def ram_gb() -> float:
    if WIN:
        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        with contextlib.suppress(Exception):
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return round(m.ullTotalPhys / 2**30, 1)
    with contextlib.suppress(Exception):
        kb = int(re.search(r"MemTotal:\s*(\d+)", Path("/proc/meminfo").read_text()).group(1))
        return round(kb / 2**20, 1)
    return 0.0


def _vendor(name: str) -> str:
    n = name.lower()
    return ("nvidia" if any(k in n for k in ("nvidia", "geforce", "quadro", "rtx", "tesla")) else
            "amd" if any(k in n for k in ("amd", "radeon")) else
            "intel" if "intel" in n else "other")


def gpus() -> list:
    out = []
    smi = _run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version,compute_cap", "--format=csv,noheader,nounits"])
    for line in smi.splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) >= 2:
            with contextlib.suppress(Exception):
                out.append({"name": p[0], "vendor": "nvidia", "vram_gb": round(float(p[1]) / 1024, 1),
                            "driver": p[2] if len(p) > 2 else "", "compute_cap": p[3] if len(p) > 3 else "",
                            "dedicated": True, "cuda": True})
    if WIN:
        # dedicated VRAM from the driver registry (Win32_VideoController.AdapterRAM stops at 4 GB)
        reg = _ps_json(r"Get-ItemProperty 'HKLM:\SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*'"
                       r" -ErrorAction SilentlyContinue | Select-Object DriverDesc,'HardwareInformation.qwMemorySize'")
        for r in reg:
            name = str(r.get("DriverDesc") or "").strip()
            if not name or any(g["name"].lower() == name.lower() for g in out):
                continue
            if any(k in name.lower() for k in ("basic display", "remote", "virtual", "parsec", "meta")):
                continue
            mem = r.get("HardwareInformation.qwMemorySize") or 0
            vram = round(float(mem) / 2**30, 1) if mem else 0.0
            v = _vendor(name)
            integrated = v == "intel" and "arc" not in name.lower() or vram < 1
            out.append({"name": name, "vendor": v, "vram_gb": vram, "dedicated": not integrated, "cuda": False})
    elif not out:
        for line in _run(["lspci"]).splitlines():
            if re.search(r"VGA|3D controller", line):
                name = line.split(":", 2)[-1].strip()
                out.append({"name": name, "vendor": _vendor(name), "vram_gb": 0.0, "dedicated": _vendor(name) != "intel",
                            "cuda": False})
    return out


def torch_state() -> dict:
    try:
        import torch  # noqa: F401
    except Exception:
        return {"installed": False}
    import torch
    d = {"installed": True, "version": torch.__version__, "cuda": bool(torch.cuda.is_available())}
    if d["cuda"]:
        with contextlib.suppress(Exception):
            d["device"] = torch.cuda.get_device_name(0)
    return d


def has(mod: str) -> bool:
    try:
        __import__(mod)
        return True
    except Exception:
        return False


def detect() -> dict:
    free = 0.0
    with contextlib.suppress(Exception):
        free = round(shutil.disk_usage(ROOT).free / 1e9, 1)
    return {"computer": platform.node(), "os": f"{platform.system()} {platform.release()}", "python": platform.python_version(),
            "cpu": cpu(), "ram_gb": ram_gb(), "gpus": gpus(), "disk_free_gb": free, "torch": torch_state(),
            "docling": has("docling"), "onnxruntime": has("onnxruntime"),
            "settings": {k: os.environ.get(k, "") for k in ("RAG_DEVICE", "PDF_ENGINE", "JAN_API_URL")}}


# ---------------------------------------------------------------------------
#  Verdicts
# ---------------------------------------------------------------------------
def best_gpu(hw: dict) -> dict:
    g = [x for x in hw["gpus"] if x.get("dedicated")]
    return max(g, key=lambda x: (x.get("cuda", False), x.get("vram_gb", 0)), default={})


def options(hw: dict) -> list:
    g = best_gpu(hw)
    nv = g if g.get("vendor") == "nvidia" else {}
    vram = g.get("vram_gb", 0)
    threads = hw["cpu"].get("threads") or 1
    ram = hw["ram_gb"]
    opts = []

    def add(oid, name, verdict, why, how=""):
        opts.append({"id": oid, "name": name, "verdict": verdict, "why": why, "how": how})

    # 1. embedding on the GPU
    if hw["settings"].get("RAG_DEVICE") == "dml":
        add("embed_gpu", "Embedding on the graphics card", "on", "RAG_DEVICE=dml is set.", "")
    elif g and vram >= 4:
        add("embed_gpu", "Embedding on the graphics card", "yes",
            f"{g['name']} with {vram:g} GB – DirectML runs the search model on it.",
            "Panel step 4 → 'Speed test on the GPU'; if faster than the CPU test: ⚙ Settings → Embedding runs on → GPU.")
    elif hw["gpus"]:
        add("embed_gpu", "Embedding on the graphics card", "slow",
            "Only an integrated or small graphics chip – often not faster than the CPU.",
            "Run the GPU speed test only out of curiosity; the CPU is the safe choice.")
    else:
        add("embed_gpu", "Embedding on the graphics card", "no", "No usable graphics card found.", "")

    # 2. Docling PDF engine (tables, better OCR, layout)
    pdf_on = hw["settings"].get("PDF_ENGINE") == "docling"
    if PY >= (3, 15):
        add("docling", "Docling PDF engine (tables, layout, better OCR)", "no",
            f"Python {hw['python']}: PyTorch/Docling have no packages for it yet.",
            "Install Python 3.12 or 3.13 next to it and run install.ps1 with it.")
    elif hw["docling"]:
        cuda = hw["torch"].get("cuda")
        add("docling", "Docling PDF engine (tables, layout, better OCR)", "on" if pdf_on else "yes",
            "Installed" + (" – runs on the graphics card (CUDA)." if cuda else " – runs on the CPU (slower)."),
            "" if pdf_on else "⚙ Settings → PDF engine → Docling, or panel step 1 → 'Re-convert one book with Docling'.")
    elif nv and vram >= 6:
        add("docling", "Docling PDF engine (tables, layout, better OCR)", "yes",
            f"NVIDIA {nv['name']} with {vram:g} GB: fast (about 1–3 s per page).",
            "Panel step 8 → 'Install the Docling PDF engine' (~3 GB download, once).")
    elif ram >= 16 and threads >= 8:
        add("docling", "Docling PDF engine (tables, layout, better OCR)", "slow",
            f"No NVIDIA card – the CPU ({threads} threads, {ram:g} GB RAM) can run it, roughly 5–20 s per page.",
            "Worth it only for single books with many tables (e.g. Bulkowski).")
    else:
        add("docling", "Docling PDF engine (tables, layout, better OCR)", "no",
            f"Too little for it: {ram:g} GB RAM, {threads} threads, no NVIDIA card.", "")

    # 3. local reranker
    add("reranker", "Local reranker (better order of search results)",
        "yes" if ram >= 8 else "slow", f"{ram:g} GB RAM, {threads} threads – about 1–3 s per search."
        if ram >= 8 else f"Only {ram:g} GB RAM – it works but competes with Jan for memory.",
        "Panel step 8 → 'Download the local reranker', then GUIDE 14.1.")

    # 4. quality measurement
    add("evaluate", "Quality measurement (does search find the right passage, are answers grounded)", "yes",
        "Runs anywhere; needs the LLM server for writing the questions and judging the answers.",
        "Panel step 8 → 'Measure search & answer quality'. Run it before and after every change.")

    # 5. local LLM (information only – the data-centre Qwen stays the brain)
    if nv and vram >= 24:
        llm = ("yes", f"{vram:g} GB VRAM: a 32B model in Q4 fits.")
    elif nv and vram >= 14:
        llm = ("yes", f"{vram:g} GB VRAM: a 14B model in Q4 fits fully (or a 30B-A3B MoE with part in RAM).")
    elif nv and vram >= 8:
        llm = ("slow", f"{vram:g} GB VRAM: 7–8B models only – clearly weaker than the server's Qwen.")
    else:
        llm = ("no", "No NVIDIA card with enough VRAM.")
    add("local_llm", "Local LLM as a backup (when the server is off)", llm[0], llm[1],
        "Optional: Jan → local model, or LM Studio/Ollama with an OpenAI-compatible URL. The server's Qwen stays the main brain."
        if llm[0] != "no" else "")

    # 6. disk
    docs = sum(f.stat().st_size for f in (ROOT / "Documents").rglob("*") if f.is_file()) / 1e9 if (ROOT / "Documents").exists() else 0
    need = max(20.0, docs * 2)
    add("disk", "Free disk space", "yes" if hw["disk_free_gb"] >= need else "slow",
        f"{hw['disk_free_gb']:g} GB free (the RAG database grows about as big as Documents: {docs:.1f} GB).",
        "" if hw["disk_free_gb"] >= need else "Free some space before converting many new books.")
    return opts


ICON = {"yes": "✅", "slow": "🟡", "no": "❌", "on": "🟢"}


def report(hw: dict, opts: list) -> str:
    c = hw["cpu"]
    L = [f"# What can this computer run? – {hw['computer']}", "",
         "| Part | Found |", "|---|---|",
         f"| System | {hw['os']}, Python {hw['python']} |",
         f"| CPU | {c.get('name')} – {c.get('cores') or '?'} cores / {c.get('threads')} threads |",
         f"| RAM | {hw['ram_gb']:g} GB |"]
    for g in hw["gpus"] or [{"name": "none found", "vram_gb": 0}]:
        kind = "" if not g.get("vendor") else (" (dedicated)" if g.get("dedicated") else " (integrated)")
        L.append(f"| Graphics | {g['name']}{kind}" + (f" – {g['vram_gb']:g} GB" if g.get("vram_gb") else "")
                 + (" – CUDA" if g.get("cuda") else "") + " |")
    L.append(f"| Disk free | {hw['disk_free_gb']:g} GB |")
    t = hw["torch"]
    if t.get("installed"):
        L.append(f"| PyTorch | {t.get('version')} – " + ("CUDA on " + t.get("device", "GPU") if t.get("cuda") else "CPU only") + " |")
    L += ["", "## Options", "", "| | Option | Why | How to turn it on |", "|---|---|---|---|"]
    L += [f"| {ICON[o['verdict']]} | {o['name']} | {o['why']} | {o['how']} |" for o in opts]
    L += ["", "✅ can run well · 🟡 possible but slow · ❌ not on this computer · 🟢 already on", "",
          "Thinking (Destileria, cards, code repair, answers) always goes to the LLM server (JAN_API_URL)."]
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
#  --install docling
# ---------------------------------------------------------------------------
def install_docling(force: bool) -> int:
    hw = detect()
    o = next(x for x in options(hw) if x["id"] == "docling")
    say(f"{ICON[o['verdict']]} {o['name']}: {o['why']}")
    if o["verdict"] == "no" and not force:
        say("❌ Not installing – this computer cannot run it well (use --force to install anyway).")
        return 1
    if hw["docling"] and (hw["torch"].get("cuda") or not best_gpu(hw).get("cuda")):
        say("✅ Already installed.")
        return 0
    pip = [sys.executable, "-m", "pip", "install", "--upgrade"]
    if best_gpu(hw).get("cuda") and not hw["torch"].get("cuda"):
        say("\n1/2 PyTorch with CUDA for the NVIDIA card (~2.5 GB) …")
        r = subprocess.run(pip + ["torch", "torchvision", "--index-url", "https://download.pytorch.org/whl/cu128"])
        if r.returncode != 0:
            say("❌ PyTorch install failed – see above.")
            return 1
    say("\n2/2 Docling …")
    r = subprocess.run(pip + ["docling"])
    if r.returncode != 0:
        say("❌ Docling install failed – see above.")
        return 1
    t = torch_state()
    say(f"\n✅ Docling installed. PyTorch {t.get('version')} – " + ("CUDA: " + t.get("device", "") if t.get("cuda") else "CPU"))
    say("   The first book downloads Docling's layout/table/OCR models (~0.5 GB) once.")
    say("   Use it: ⚙ Settings → PDF engine → Docling, or step 1 → 'Re-convert one book with Docling'.")
    return 0


def main() -> int:
    if "--install" in sys.argv:
        what = sys.argv[sys.argv.index("--install") + 1] if len(sys.argv) > sys.argv.index("--install") + 1 else ""
        if what != "docling":
            say("Usage: hardware.py --install docling [--force]")
            return 2
        return install_docling("--force" in sys.argv)
    say("Looking at this computer …")
    hw = detect()
    opts = options(hw)
    REPORTS.mkdir(exist_ok=True)
    OUT_JSON.write_text(json.dumps({"hardware": hw, "options": opts}, ensure_ascii=False, indent=1), encoding="utf-8")
    text = report(hw, opts)
    (REPORTS / "hardware.md").write_text(text, encoding="utf-8")
    say(text)
    say("Report: Reports\\hardware.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
