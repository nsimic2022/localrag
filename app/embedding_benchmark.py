#!/usr/bin/env python3
"""
embedding_benchmark.py – which embedding model gives the best RAG database for YOUR books?

For each model it builds a small test database from the same sample of books (in a separate folder,
in _reports\\embedding_test – the real RAG_DB is never touched), then asks the same questions and checks
whether the right passage comes back. Questions are written by Qwen from random passages of the
sample books, in English AND Serbian. Every result list is also re-ranked (rerank.py: the local
bge-reranker-v2-m3 and/or the LLM server) and searched with other keyword-boost weights, to see what helps.

Measures: seconds per book, chunks per second, database size, hit@1 / hit@5 / hit@10 / MRR (EN and SR).
Resumable: stop with Ctrl+C (or "Stop" in the panel) and run again – finished work is reused.

  py embedding_benchmark.py                             # default: 25 books, 120 questions, 3 models, CPU
  py embedding_benchmark.py --books 15 --questions 80  # smaller / faster
  py embedding_benchmark.py --models minilm,e5-large   # only some models
  py embedding_benchmark.py --dml                      # also a speed test of e5-large on the Intel GPU (DirectML)
  py embedding_benchmark.py --no-rerank                # skip the re-ranking part
  py embedding_benchmark.py --models e5-large --rerankers local,llm --weights 0.6,0.9
                                                       # tune search for the model RAG_DB uses:
                                                       # rerankers local / llm, RAG_HYBRID_WEIGHT values
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import contextlib
import json
import os
import queue
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
MCP = APP_DIR.parent if APP_DIR.name.lower() == "app" else APP_DIR     # data root
REP = MCP / "Reports" if (MCP / "Reports").exists() or not (MCP / "_reports").exists() else MCP / "_reports"
DOK = MCP / "Documents" if (MCP / "Documents").exists() or not (MCP / "Dokumenti").exists() else MCP / "Dokumenti"
CACHE = MCP / "Models" if (MCP / "Models").exists() or not (MCP / "Modeli").exists() else MCP / "Modeli"
REPORT = REP / "embedding_benchmark.md"
sys.path.insert(0, str(APP_DIR))

MODELS = {
    "minilm":   {"MODEL_NAME": "Xenova/all-MiniLM-L6-v2", "RAG_DTYPE": "fp32", "opis": "OLD model, comparison only (English, 384) – NOT used for RAG_DB"},
    "e5-large": {"MODEL_NAME": "Xenova/multilingual-e5-large", "RAG_DTYPE": "q8", "opis": "multilingual, 1024 – THE model RAG_DB uses"},
    "bge-m3":   {"MODEL_NAME": "Xenova/bge-m3", "RAG_DTYPE": "q8", "opis": "multilingual, 1024 (CLS model, mean pooling here)"},
    "e5-base":  {"MODEL_NAME": "Xenova/multilingual-e5-base", "RAG_DTYPE": "q8", "opis": "multilingual, 768 (middle option)"},
}


def say(*a):
    print(*a, flush=True)


def arg(name, default=None):
    a = sys.argv[1:]
    return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else default


# ---------------------------------------------------------------------------
#  tiny MCP stdio client for mcp-local-rag with its own settings
# ---------------------------------------------------------------------------
def find_npx():
    import shutil
    for c in (os.environ.get("RAG_NPX", ""), shutil.which("npx.cmd") or "", shutil.which("npx") or ""):
        if c and Path(c).exists():
            return c
    for root in (Path.home() / "nodejs", MCP / "nodejs"):
        for p in sorted(root.glob("node-v*/npx.cmd")) + sorted(root.glob("node-v*/bin/npx")):
            return str(p)
    return None


class Rag:
    def __init__(self, db: Path, model: dict, device: str = "cpu", extra_env: dict = None):
        npx = find_npx()
        if not npx:
            raise SystemExit("npx not found – Node.js is needed (GUIDE 2.3)")
        db.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, BASE_DIR=str(DOK), DB_PATH=str(db), CACHE_DIR=str(CACHE),
                   MODEL_NAME=model["MODEL_NAME"], RAG_DTYPE=model["RAG_DTYPE"], RAG_DEVICE=device)
        env.pop("RAG_RERANK_CMD", None)
        env.update(extra_env or {})
        env["PATH"] = str(Path(npx).parent) + os.pathsep + env.get("PATH", "")
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}
        self.p = subprocess.Popen([npx, "-y", "mcp-local-rag@0.23.5"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=env, cwd=str(DOK), text=True,
                                  encoding="utf-8", errors="replace", **kw)
        self.q = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.i = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "embedding-benchmark", "version": "1"}}, 900)
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

    def _read(self):
        for line in self.p.stdout:
            self.q.put(line)
        self.q.put(None)

    def send(self, m):
        self.p.stdin.write(json.dumps(m) + "\n")
        self.p.stdin.flush()

    def rpc(self, method, params, timeout=600):
        self.i += 1
        rid = self.i
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        end = time.time() + timeout
        while time.time() < end:
            try:
                line = self.q.get(timeout=max(0.1, end - time.time()))
            except queue.Empty:
                continue
            if line is None:
                raise RuntimeError("mcp-local-rag stopped (model download failed? disk full?)")
            line = line.strip()
            if line.startswith("{"):
                with contextlib.suppress(json.JSONDecodeError):
                    msg = json.loads(line)
                    if msg.get("id") == rid:
                        if "error" in msg:
                            raise RuntimeError(str(msg["error"].get("message", msg["error"]))[:300])
                        return msg.get("result", {})
        raise RuntimeError(f"timeout ({method})")

    def tool(self, name, args, timeout=600):
        r = self.rpc("tools/call", {"name": name, "arguments": args}, timeout)
        text = "".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
        if r.get("isError"):
            raise RuntimeError(text[:300])
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    def close(self):
        with contextlib.suppress(Exception):
            self.p.stdin.close()
            self.p.wait(timeout=20)
        with contextlib.suppress(Exception):
            self.p.kill()


# ---------------------------------------------------------------------------
#  sample books + questions
# ---------------------------------------------------------------------------
def sample_books(n: int) -> list:
    rnd = random.Random(42)
    doms = [d for d in sorted(DOK.iterdir()) if d.is_dir() and not d.name.startswith("_")]
    pool = {}
    for d in doms:
        fs = [p for p in d.rglob("*.md") if not p.name.startswith("_") and 80_000 < p.stat().st_size < 2_500_000]
        if fs:
            pool[d.name] = sorted(fs)
    total = sum(len(v) for v in pool.values())
    out = []
    for dom, fs in pool.items():                         # proportional, at least 1 per domain
        k = max(1, round(n * len(fs) / total))
        out += rnd.sample(fs, min(k, len(fs)))
    rnd.shuffle(out)
    return out[:n]


def passages(p: Path) -> list:
    t = p.read_text(encoding="utf-8", errors="replace")
    t = re.sub(r"```.*?```", "\n\n", t, flags=re.S)
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    out = []
    for para in re.split(r"\n\s*\n", t):
        para = para.strip()
        if 450 <= len(para) <= 1600 and not para.startswith(("#", "|", "-", "*", ">")):
            letters = sum(c.isalpha() for c in para) / len(para)
            if letters > 0.7:
                out.append(para)
    return out


QSYS = ("You write test questions for a search engine over technical books. Given ONE passage, write a specific "
        "question that this passage answers (a reader's real question – do not mention 'the passage', 'the author' "
        "or 'the book'; use the technical terms a reader would use). Give it in English and in Serbian (latin script). "
        "Reply ONLY with JSON: {\"en\": \"...\", \"sr\": \"...\"}")


def make_questions(books: list, n: int, path: Path) -> list:
    qs = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    if len(qs) >= n:
        return qs[:n]
    from rerank import _model, _post
    rnd = random.Random(7 + len(qs))
    cand = {b: passages(b) for b in books}
    cand = {b: v for b, v in cand.items() if v}
    keys = sorted(cand, key=str)
    tries = 0
    while len(qs) < n and tries < n * 3:
        tries += 1
        b = rnd.choice(keys)
        para = rnd.choice(cand[b])
        try:
            res = _post({"model": _model(), "temperature": 0.3, "max_tokens": 300,
                         "messages": [{"role": "system", "content": QSYS}, {"role": "user", "content": para}],
                         **config.no_think()})
            txt = res["choices"][0]["message"]["content"]
            j = json.loads(re.search(r"\{.*\}", txt, re.S).group(0))
            if j.get("en") and j.get("sr"):
                qs.append({"file": b.name, "rel": str(b.relative_to(DOK)), "passage": para, "en": j["en"], "sr": j["sr"]})
                path.write_text(json.dumps(qs, ensure_ascii=False, indent=1), encoding="utf-8")
                say(f"   question {len(qs)}/{n}: {j['en'][:90]}")
        except Exception as e:
            say(f"   (Qwen: {type(e).__name__}: {str(e)[:120]} – LLM server reachable?)")
            if tries > 5 and not qs:
                raise SystemExit("The LLM server does not answer – start it (or check JAN_API_URL) and run again.")
    return qs


# ---------------------------------------------------------------------------
#  evaluation
# ---------------------------------------------------------------------------
def words(t: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]{4,}", t.lower())}


def is_hit(r: dict, q: dict) -> bool:
    if Path(str(r.get("filePath", ""))).name != q["file"]:
        return False
    a, b = words(q["passage"]), words(r.get("text", ""))
    return bool(a and b) and len(a & b) / min(len(a), len(b)) >= 0.5


def metrics(ranks: list) -> dict:
    n = max(1, len(ranks))
    return {"hit1": sum(1 for r in ranks if r == 1) / n, "hit5": sum(1 for r in ranks if r and r <= 5) / n,
            "hit10": sum(1 for r in ranks if r and r <= 10) / n, "mrr": sum(1 / r for r in ranks if r) / n}


def rank_of(results: list, q: dict, k: int = 10):
    for i, r in enumerate(results[:k], 1):
        if is_hit(r, q):
            return i
    return None


def dir_size(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1e9


def run_model(name: str, model: dict, books: list, qs: list, out: Path, device: str, rerankers: list, speed_only: bool,
              weights: list = ("0.6",)):
    tag = name + ("-dml" if device == "dml" else "")
    db = out / tag
    stf = out / f"{tag}.json"
    st = json.loads(stf.read_text(encoding="utf-8")) if stf.exists() else {"ingest": {}, "ranks": {}, "secs": {}}
    st.setdefault("secs", {})
    save = lambda: stf.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    say(f"\n=== {tag}: {model['MODEL_NAME']} ({model['RAG_DTYPE']}, {device}) – {model['opis']}")
    rag = Rag(db, model, device)
    try:
        todo = [b for b in (books[:3] if speed_only else books) if b.name not in st["ingest"]]
        for i, b in enumerate(todo, 1):
            t0 = time.time()
            r = rag.tool("ingest_file", {"filePath": str(b)}, timeout=6 * 3600)
            dt = time.time() - t0
            ch = int(r.get("chunkCount", 0)) if isinstance(r, dict) else 0
            st["ingest"][b.name] = {"s": round(dt, 1), "chunks": ch}
            save()
            say(f"   [{len(st['ingest'])}/{len(books[:3] if speed_only else books)}] ingest {b.name[:60]}: {ch} chunks, {dt:.0f}s ({ch / max(dt, 0.1):.1f} chunks/s)")
    finally:
        rag.close()
    if speed_only:
        return st
    from rerank import rerank
    for w in weights:
        keys = [f"{lang}|w{w}" + (f"|{e}" if e else "") for lang in ("en", "sr") for e in [""] + list(rerankers)]
        if all(len(st["ranks"].get(k, [])) == len(qs) for k in keys):
            continue
        rag = Rag(db, model, device, {"RAG_HYBRID_WEIGHT": str(w)})
        try:
            for lang in ("en", "sr"):
                base = f"{lang}|w{w}"
                if all(len(st["ranks"].get(base + (f"|{e}" if e else ""), [])) == len(qs) for e in [""] + list(rerankers)):
                    continue
                ranks = {e: [] for e in [""] + list(rerankers)}
                secs = {e: 0.0 for e in rerankers}
                for j, q in enumerate(qs, 1):
                    res = rag.tool("query_documents", {"query": q[lang], "limit": 20})
                    res = res if isinstance(res, list) else res.get("results", []) if isinstance(res, dict) else []
                    ranks[""].append(rank_of(res, q))
                    for e in rerankers:
                        t0 = time.time()
                        ranks[e].append(rank_of(rerank(q[lang], res, 10, e), q))
                        secs[e] += time.time() - t0
                    if j % 20 == 0:
                        say(f"   weight {w} · {lang}: {j}/{len(qs)} questions")
                for e, r in ranks.items():
                    st["ranks"][base + (f"|{e}" if e else "")] = r
                for e, t in secs.items():
                    st["secs"][f"{base}|{e}"] = round(t / max(1, len(qs)), 2)
                save()
        finally:
            rag.close()
    st["db_gb"] = round(dir_size(db), 2)
    save()
    return st


RR_NAME = {"local": "local reranker (bge-reranker-v2-m3)", "llm": "LLM reranker"}


def report(results: dict, books: list, qs: list, out: Path) -> str:
    L = ["# Embedding model and search test", "",
         f"{len(books)} sample books · {len(qs)} questions (each in English and Serbian) · test databases in `{out}`", "",
         "| Model / search | s / book | chunks / s | DB size (sample) | EN hit@1 | EN hit@5 | EN MRR | SR hit@1 | SR hit@5 | SR MRR | s / query |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    pct = lambda x: f"{100 * x:.0f}%"

    def cells(st, suffix):
        row = []
        for lang in ("en", "sr"):
            r = st.get("ranks", {}).get(lang + suffix)
            m = metrics(r) if r else None
            row += [pct(m["hit1"]), pct(m["hit5"]), f"{m['mrr']:.2f}"] if m else ["–", "–", "–"]
        return row

    for tag, st in results.items():
        ing = st.get("ingest", {})
        s = sum(v["s"] for v in ing.values())
        ch = sum(v["chunks"] for v in ing.values())
        first = True
        ws = sorted({k.split("|")[1][1:] for k in st.get("ranks", {}) if "|" in k})
        for w in ws:
            head = [tag if first else "", f"{s / max(1, len(ing)):.0f}" if first else "", f"{ch / max(s, 0.1):.1f}" if first else "",
                    f"{st.get('db_gb', 0):.2f} GB" if first else ""]
            L.append("| " + " | ".join([head[0] + f" · keyword weight {w}"] + head[1:] + cells(st, f"|w{w}") + [""]) + " |")
            first = False
            for e in ("local", "llm"):
                if st["ranks"].get(f"en|w{w}|{e}") or st["ranks"].get(f"sr|w{w}|{e}"):
                    sec = st.get("secs", {}).get(f"en|w{w}|{e}")
                    L.append("| " + " | ".join([f"↳ + {RR_NAME[e]}", "", "", ""] + cells(st, f"|w{w}|{e}") +
                                               [f"{sec:.2f}" if sec is not None else ""]) + " |")
    L += ["", "**How to read:** hit@5 = in how many questions the right passage was among the first 5 results "
          "(what the assistant in Jan actually reads). MRR = 1.0 if it is always first. Higher is better. "
          "*keyword weight* = `RAG_HYBRID_WEIGHT` of mcp-local-rag (0 = meaning only; higher = exact words count more). "
          "*s / query* = extra time the reranker adds per search.",
          "Speed of the full database ≈ total chunks of all books / chunks per second (see the RAG status for the chunk count)."]
    return "\n".join(L)


def main():
    out = Path(arg("--out", str(REP / "embedding_test")))
    nb, nq = int(arg("--books", "25")), int(arg("--questions", "120"))
    names = arg("--models", "minilm,e5-large,bge-m3").split(",")
    rerankers = [] if "--no-rerank" in sys.argv else [e.strip() for e in arg("--rerankers", "local,llm").split(",") if e.strip()]
    from rerank import local_ready
    if "local" in rerankers and not local_ready():
        say("⚪ local reranker not downloaded – skipped (py rerank.py --download)")
        rerankers.remove("local")
    weights = [w.strip() for w in arg("--weights", "0.6").split(",") if w.strip()]
    out.mkdir(parents=True, exist_ok=True)
    say(f"📂 Test databases: {out}   (the real RAG_DB is not touched)")
    bf = out / "books.json"
    if bf.exists():
        books = [DOK / r for r in json.loads(bf.read_text(encoding="utf-8")) if (DOK / r).exists()]
    else:
        books = sample_books(nb)
        bf.write_text(json.dumps([str(b.relative_to(DOK)) for b in books], ensure_ascii=False, indent=1), encoding="utf-8")
    say(f"📚 {len(books)} sample books from: " + ", ".join(sorted({b.parent.name for b in books})))
    say("❓ Questions (LLM server needed)…")
    qs = make_questions(books, nq, out / "questions.json")
    results = {}
    for nm in names:
        nm = nm.strip()
        if nm not in MODELS:
            say(f"⚠ unknown model {nm!r} – known: {', '.join(MODELS)}")
            continue
        try:
            results[nm] = run_model(nm, MODELS[nm], books, qs, out, "cpu", rerankers if nm == "e5-large" else [], False,
                                    weights if nm == "e5-large" else ["0.6"])
        except KeyboardInterrupt:
            say("\n🛑 Stopped – run again to continue.")
            return
        except Exception as e:
            say(f"❌ {nm}: {type(e).__name__}: {e}")
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(report(results, books, qs, out), encoding="utf-8")
    if "--dml" in sys.argv:
        with contextlib.suppress(Exception):
            results["e5-large-dml"] = run_model("e5-large", MODELS["e5-large"], books, qs, out, "dml", [], True)
    txt = report(results, books, qs, out)
    REPORT.write_text(txt, encoding="utf-8")
    say("\n" + txt + f"\n\n📄 {REPORT}")


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):        # Windows pipes/files are cp1252: never crash on emoji
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    main()
