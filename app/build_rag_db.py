#!/usr/bin/env python3
"""
build_rag_db.py – builds the RAG database from all Markdown in Documents with the multilingual embedding model.

Default model: multilingual-e5-large (GUIDE 15)
(100 languages incl. Serbian, 1024-dim), int8 (q8) for speed on the CPU. Database: MCP\\RAG_DB.

  py build_rag_db.py --test     # 2 books into a throw-away test DB: checks the model loads, measures speed,
                                 # estimates how long the whole database will take
  py build_rag_db.py            # builds/continues RAG_DB (days; Ctrl+C / Stop any time, it continues)
  py build_rag_db.py --domain Python  # only one domain (others can follow later, same database)
  --gpu (or env RAG_DEVICE=dml)        # embed on the GPU (NVIDIA/AMD/Intel) through DirectML instead of the CPU

Uses one long-running mcp-local-rag process (the model is loaded once), stops by itself if the disk gets full,
refuses to mix two different models in one database.
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import json
import threading
import os
import shutil
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
MCP = APP_DIR.parent if APP_DIR.name.lower() == "app" else APP_DIR     # data root
DOK = MCP / "Documents" if (MCP / "Documents").exists() or not (MCP / "Dokumenti").exists() else MCP / "Dokumenti"
sys.path.insert(0, str(APP_DIR))
from embedding_benchmark import Rag  # noqa: E402  (same small MCP client)

MODEL = os.environ.get("RAG_MODEL_NAME", "Xenova/multilingual-e5-large")
DEVICE = "dml" if "--gpu" in sys.argv else os.environ.get("RAG_DEVICE", "cpu")   # dml = any Windows GPU (NVIDIA/AMD/Intel) through DirectML
# int8 (q8) is fastest on the CPU; GPUs (DirectML) are often faster with fp16 – but a database never mixes precisions,
# so an existing database keeps its own (RAG_DB\_model.json); only a NEW database picks fp16 for the GPU.
def _existing_dtype():
    db = Path(os.environ.get("RAG_DB_PATH") or (APP_DIR.parent if APP_DIR.name.lower() == "app" else APP_DIR) / "RAG_DB")
    try:
        return json.loads((db / "_model.json").read_text(encoding="utf-8")).get("RAG_DTYPE")
    except Exception:
        return None


DB_DTYPE = _existing_dtype()
DTYPE = os.environ.get("RAG_DTYPE") or DB_DTYPE or ("fp16" if DEVICE == "dml" else "q8")
MIN_FREE_GB = float(os.environ.get("MIN_FREE_GB", "8"))


def say(*a):
    print(*a, flush=True)


def arg(name, default=None):
    a = sys.argv[1:]
    return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else default


def all_md(domain: str = "") -> list:
    root = DOK / domain if domain else DOK
    out = []
    for p in sorted(root.rglob("*.md")):
        rel = p.relative_to(DOK)
        if p.name.startswith("_") or any(part.startswith(".") for part in rel.parts) or \
                any(part.startswith("_") and part not in ("_Knowledge", "_Znanje") for part in rel.parts[:-1]):
            continue                                       # _export\, _cards\ etc. are not sources
        out.append(p)
    return out


def free_gb() -> float:
    return shutil.disk_usage(MCP).free / 1e9


def fmt(sec: float) -> str:
    sec = int(sec)
    if sec < 120:
        return f"{sec} s"
    if sec >= 86400:
        return f"{sec / 86400:.1f} days"
    if sec >= 3600:
        return f"{sec / 3600:.1f} h"
    return f"{sec / 60:.0f} min"


_SPEED = {"bytes": 0.0, "sec": 0.0, "bytes_per_chunk": 0.0}


def _ticker(p: Path, stop: threading.Event) -> None:
    """While a book is being embedded: one line that updates every 2 s – time, estimated %, estimated chunks."""
    size = p.stat().st_size
    t0 = time.time()
    bpc = _SPEED["bytes_per_chunk"] or 1150.0
    est_chunks = size / bpc
    while not stop.wait(2):
        el = time.time() - t0
        if _SPEED["sec"] > 0:
            total = size / (_SPEED["bytes"] / _SPEED["sec"])
            pct = min(99, el / max(total, 1) * 100)
            msg = f"      embedding · {fmt(el)} · ~{pct:.0f}% · ~{int(est_chunks * pct / 100)}/{int(est_chunks)} chunks · ~{fmt(max(0, total - el))} left for this book"
        else:
            msg = f"      embedding · {fmt(el)} · ~{int(est_chunks)} chunks in this book · measuring the speed on the first book…"
        print("\r" + msg.ljust(110), end="", file=sys.stderr, flush=True)
    print("\r" + " " * 110 + "\r", end="", file=sys.stderr, flush=True)


def ingest_one(rag: Rag, p: Path) -> int:
    stop = threading.Event()
    th = threading.Thread(target=_ticker, args=(p, stop), daemon=True)
    th.start()
    t = time.time()
    try:
        ch = _ingest_one(rag, p)
    finally:
        stop.set()
        th.join(3)
    if ch:
        dt = time.time() - t
        _SPEED["bytes"] += p.stat().st_size
        _SPEED["sec"] += dt
        _SPEED["bytes_per_chunk"] = _SPEED["bytes"] / max(1, (_SPEED.get("chunks", 0) + ch))
        _SPEED["chunks"] = _SPEED.get("chunks", 0) + ch
    return ch


def _ingest_one(rag: Rag, p: Path) -> int:
    last = None
    for attempt in range(4):
        try:
            r = rag.tool("ingest_file", {"filePath": str(p)}, timeout=6 * 3600)
            return int(r.get("chunkCount", 0)) if isinstance(r, dict) else 0
        except RuntimeError as e:
            last = e
            if "stopped" in str(e):
                raise
            time.sleep(3 * (attempt + 1))
    raise last


def proba(dtype: str = ""):
    dtype = dtype or DTYPE
    db = (MCP / "Reports" if (MCP / "Reports").exists() or not (MCP / "_reports").exists() else MCP / "_reports") / f"rag_speed_test_{DEVICE}_{dtype}_{datetime.now():%Y%m%d_%H%M%S}"
    books = sorted((p for p in all_md() if 300_000 < p.stat().st_size < 900_000), key=lambda p: p.stat().st_size)
    books = [books[len(books) // 3], books[2 * len(books) // 3]] if len(books) >= 3 else books[:2]
    if not books:
        raise SystemExit("No suitable books in Documents.")
    say(f"🧪 Test: model {MODEL} ({dtype}, {DEVICE}) – 2 books into {db}")
    say("   First run downloads the model (~600 MB–2 GB) into Models\\ – that can take a while.")
    t0 = time.time()
    rag = Rag(db, {"MODEL_NAME": MODEL, "RAG_DTYPE": dtype}, DEVICE)
    try:
        mb = sec = chunks = 0.0
        for i, b in enumerate(books, 1):
            say(f"[{i}/{len(books)}] {b.relative_to(DOK)}  ({b.stat().st_size / 1e6:.1f} MB)")
            t = time.time()
            ch = ingest_one(rag, b)
            dt = time.time() - t
            mb += b.stat().st_size / 1e6
            sec += dt
            chunks += ch
            say(f"      ✅ {ch} chunks in {dt:.0f}s  ({ch / max(dt, 0.1):.1f} chunks/s)")
        res = rag.tool("query_documents", {"query": "how to read a file line by line", "limit": 3})
        hits = res if isinstance(res, list) else []
        say(f"   search test: {len(hits)} results" + (f" – first: {str(hits[0].get('text', ''))[:100]!r}" if hits else ""))
    finally:
        rag.close()
    total_mb = sum(p.stat().st_size for p in all_md()) / 1e6
    est = total_mb / max(mb, 0.01) * sec
    say("")
    say(f"📊 Speed: {mb / max(sec, 0.1) * 60:.1f} MB of Markdown per minute · {chunks / max(sec, 0.1):.1f} chunks/s")
    say(f"   All of Documents: {total_mb:.0f} MB → estimated {fmt(est)} for the whole new database")
    say(f"   Test database size: {sum(f.stat().st_size for f in db.rglob('*') if f.is_file()) / 1e6:.0f} MB "
        f"for {mb:.1f} MB of text → full database ≈ {sum(f.stat().st_size for f in db.rglob('*') if f.is_file()) / max(mb, 0.01) * total_mb / 1e9:.0f} GB")
    say(f"   (total test time incl. model load: {fmt(time.time() - t0)}). The test folder can be deleted: {db}")


def build():
    db = Path(arg("--db", os.environ.get("RAG_DB_PATH") or str(MCP / "RAG_DB")))
    domain = arg("--domain", "")
    db.mkdir(parents=True, exist_ok=True)
    mf = db / "_model.json"
    want = {"MODEL_NAME": MODEL, "RAG_DTYPE": DTYPE}
    if mf.exists():
        have = json.loads(mf.read_text(encoding="utf-8"))
        if {k: have.get(k) for k in want} != want:
            raise SystemExit(f"❌ {db} was built with {have} – not mixing it with {want}. Use another --db.")
    else:
        mf.write_text(json.dumps({**want, "napravljeno": datetime.now().isoformat(timespec="seconds")}, indent=1), encoding="utf-8")
    pf = db / "_progress.json"
    done = json.loads(pf.read_text(encoding="utf-8")) if pf.exists() else {}
    files = all_md(domain)
    todo = [p for p in files if str(p.relative_to(DOK)) not in done]
    todo_mb = sum(p.stat().st_size for p in todo) / 1e6
    say(f"🗄  New database: {db}")
    say(f"   model {MODEL} ({DTYPE}, {DEVICE}) · {len(files)} files · already done {len(files) - len(todo)} · left {len(todo)} ({todo_mb:.0f} MB)")
    if not todo:
        say("✅ Everything is already in the new database.")
        return
    rag = Rag(db, {"MODEL_NAME": MODEL, "RAG_DTYPE": DTYPE}, DEVICE)
    t_start, mb_done = time.time(), 0.0
    try:
        for n, p in enumerate(todo, 1):
            if free_gb() < MIN_FREE_GB:
                say(f"\n🛑 Only {free_gb():.1f} GB free on the disk – stopping. Free up space and run again (it continues).")
                break
            rel = str(p.relative_to(DOK))
            say(f"[{n}/{len(todo)}] {rel}")
            t = time.time()
            try:
                ch = ingest_one(rag, p)
            except RuntimeError as e:
                if "stopped" in str(e):              # node process died – restart once and continue
                    say(f"      ⚠ {e} – restarting mcp-local-rag")
                    rag.close()
                    rag = Rag(db, {"MODEL_NAME": MODEL, "RAG_DTYPE": DTYPE}, DEVICE)
                    ch = ingest_one(rag, p)
                else:
                    say(f"      ❌ {e}")
                    continue
            dt = time.time() - t
            mb_done += p.stat().st_size / 1e6
            done[rel] = ch
            pf.write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")
            rate = mb_done / max(time.time() - t_start, 1)
            left = (todo_mb - mb_done) / max(rate, 1e-6)
            say(f"      ✅ {ch} chunks · {dt:.0f}s · {ch / max(dt, 0.1):.1f} chunks/s · "
                f"left ≈ {fmt(left)} (done ~{datetime.now() + timedelta(seconds=left):%a %d.%m %H:%M})")
    except KeyboardInterrupt:
        say("\n🛑 Stopped – run again to continue.")
    finally:
        rag.close()
    say(f"\n📦 In the new database: {len(done)} of {len(files)} files · free disk: {free_gb():.0f} GB")


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):        # Windows pipes/files are cp1252: never crash on emoji
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if "--test" in sys.argv or "--proba" in sys.argv:
        if DEVICE == "dml" and not os.environ.get("RAG_DTYPE"):
            # the GPU: first the precision of the existing database (usable at once for new books),
            # then fp16 (usually faster on a GPU, but only for a NEW database)
            for i, dt in enumerate(dict.fromkeys([DB_DTYPE or "q8", "fp16"])):
                say(("\n" if i else "") + f"===== GPU with {dt}" + (" – the precision of your RAG database" if dt == DB_DTYPE
                                                                   else " – only for a new database") + " =====")
                proba(dt)
            say("\n➡ Compare the chunks/s with the CPU test. GPU with the database precision faster → ⚙ Settings → "
                "Embedding runs on → GPU. fp16 much faster → only worth it for a new database (Build into another folder).")
        else:
            proba()
    else:
        build()
