#!/usr/bin/env python3
"""
rerank.py – re-orders RAG search results by real relevance, best first.

Engines (RERANK_ENGINE, default "auto"):
    local – bge-reranker-v2-m3 (multilingual cross-encoder, ONNX int8) on this computer's CPU.
            No server, no network after the one-time download (~0.6 GB into Models\\).
    llm   – the LLM server (JAN_API_URL) scores the passages (slower, needs the server).
    auto  – local if the model is downloaded, else llm; if both fail the original order is kept.
    off   – keep the original order.

mcp-local-rag calls it for every query_documents search when this is set (Jan → Local-Rag → Env):
    RAG_RERANK_CMD        = C:\\...\\python.exe C:\\LocalRAG\\app\\rerank.py --query {query} --top {top}
    RAG_RERANK_TIMEOUT_MS = 30000

stdin : JSON array of results (filePath, chunkIndex, text, score, fileTitle, …)
stdout: the same objects, best first, at most --top of them. Search never breaks because of the reranker.

Other commands:
    py rerank.py --download          # download the local model (once, resumable)
    py rerank.py --test              # is it there, how fast is it, does it rank sensibly?
"local" runs in Python (onnxruntime + tokenizers) when those are installed; otherwise in Node.js through
reranker/rerank.mjs, which reuses the transformers.js that mcp-local-rag already installed (Python 3.15 has no
onnxruntime yet). Standard library otherwise.
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import contextlib
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent if APP_DIR.name.lower() == "app" else APP_DIR
MODELS = Path(os.environ.get("RAG_CACHE_DIR") or os.environ.get("CACHE_DIR") or ROOT / "Models")
LOCAL_REPO = os.environ.get("RERANK_MODEL", "onnx-community/bge-reranker-v2-m3-ONNX")
LOCAL_FILE = os.environ.get("RERANK_MODEL_FILE", "onnx/model_quantized.onnx")      # int8, ~571 MB
LOCAL_DIR = MODELS / LOCAL_REPO
HF = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
ENGINE = os.environ.get("RERANK_ENGINE", "auto").lower()
MAX_TOKENS = int(os.environ.get("RERANK_MAX_TOKENS", "384"))       # query + passage, per pair
MAX_CHARS = int(os.environ.get("RERANK_MAX_CHARS", "1500"))        # passage text before tokenising

# --- LLM engine (unchanged behaviour of the old rerank_qwen.py) -----------------------------------
API = os.environ.get("JAN_API_URL", "http://127.0.0.1:1337/v1/chat/completions")
MODEL = os.environ.get("JAN_MODEL", "")             # empty = first model the server lists
KEY = os.environ.get("JAN_API_KEY", "")
LLM_CHARS = int(os.environ.get("RERANK_LLM_CHARS", "900"))
TIMEOUT = float(os.environ.get("RERANK_TIMEOUT_S", "25"))

SYSTEM = ("You are a search relevance judge for a technical library. For each numbered passage, rate how well it "
          "answers or directly helps answer the user's question: 10 = directly answers it, 7 = very relevant, "
          "4 = same topic but does not answer, 1 = barely related, 0 = unrelated. Judge content, not wording; "
          "the question may be in another language than the passages. Reply ONLY with JSON: {\"scores\": [n0, n1, ...]} "
          "with exactly one integer per passage, in passage order.")


def _post(payload: dict) -> dict:
    req = urllib.request.Request(API, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {KEY}"} if KEY else {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8"))


def _model() -> str:
    global MODEL
    if not MODEL:
        url = API.split("/chat/completions")[0] + "/models"
        req = urllib.request.Request(url, headers={**({"Authorization": f"Bearer {KEY}"} if KEY else {})})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            MODEL = json.loads(r.read().decode("utf-8"))["data"][0]["id"]
    return MODEL


def llm_scores(query: str, texts: list) -> list:
    """Relevance 0–10 for each text (same order), judged by the LLM server. Raises on any problem."""
    parts = ["[%d] %s" % (i, re.sub(r"\s+", " ", t or "").strip()[:LLM_CHARS]) for i, t in enumerate(texts)]
    user = f"QUESTION: {query}\n\nPASSAGES:\n" + "\n\n".join(parts)
    res = _post({"model": _model(), "temperature": 0, "max_tokens": 400,
                 "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                 **config.no_think()})
    txt = res["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", txt, re.S)
    scores = json.loads(m.group(0))["scores"] if m else re.findall(r"\d+", txt)
    scores = [float(x) for x in scores]
    if len(scores) != len(texts):
        raise ValueError(f"expected {len(texts)} scores, got {len(scores)}")
    return scores


qwen_scores = llm_scores            # old name, used by embedding_benchmark.py


# --- local engine: cross-encoder in ONNX Runtime --------------------------------------------------
def _find_node() -> str:
    import shutil
    npx = os.environ.get("RAG_NPX", "")
    cands = [str(Path(npx).parent / ("node.exe" if os.name == "nt" else "node")) if npx else "",
             shutil.which("node") or ""]
    for root in (Path.home() / "nodejs", ROOT / "nodejs"):
        cands += [str(p) for p in sorted(root.glob("node-v*/node.exe")) + sorted(root.glob("node-v*/bin/node"))]
    return next((c for c in cands if c and Path(c).is_file()), "")


def _python_ort() -> bool:
    try:
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401
        return True
    except ImportError:
        return False


class NodeReranker:
    """Same model, run by transformers.js in Node (reranker/rerank.mjs)."""

    def __init__(self):
        self.node = _find_node()
        if not self.node:
            raise FileNotFoundError("Node.js not found (needed for the local reranker without onnxruntime)")
        self.script = APP_DIR / "reranker" / "rerank.mjs"

    def scores(self, query: str, texts: list) -> list:
        import subprocess
        env = dict(os.environ, MODELS_DIR=str(MODELS), RERANK_MODEL=LOCAL_REPO, RERANK_MAX_TOKENS=str(MAX_TOKENS))
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
        p = subprocess.run([self.node, str(self.script), "--score"], input=json.dumps({"query": query, "texts": texts}).encode("utf-8"),
                           capture_output=True, env=env, timeout=float(os.environ.get("RERANK_NODE_TIMEOUT_S", "25")), **kw)
        if p.returncode != 0:
            raise RuntimeError(p.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or f"exit {p.returncode}")
        s = json.loads(p.stdout.decode("utf-8"))["scores"]
        if len(s) != len(texts):
            raise ValueError(f"expected {len(texts)} scores, got {len(s)}")
        return [float(x) for x in s]


class LocalReranker:
    """bge-reranker-v2-m3 (or any ONNX sequence-classification cross-encoder with a tokenizer.json)."""

    def __init__(self, folder: Path = LOCAL_DIR, model_file: str = LOCAL_FILE):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        mp, tp = folder / model_file, folder / "tokenizer.json"
        if not mp.is_file() or not tp.is_file():
            raise FileNotFoundError(f"local reranker not downloaded ({folder}) – run: py rerank.py --download")
        self.tok = Tokenizer.from_file(str(tp))
        pad_id = self.tok.token_to_id("<pad>")
        self.tok.enable_padding(pad_id=1 if pad_id is None else pad_id, pad_token="<pad>")
        self.tok.enable_truncation(max_length=MAX_TOKENS, strategy="only_second")
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, (os.cpu_count() or 2) - 1)
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess = ort.InferenceSession(str(mp), so, providers=["CPUExecutionProvider"])
        self.inputs = {i.name: i for i in self.sess.get_inputs()}
        b = self.sess.get_inputs()[0].shape[0]
        self.fixed = b if isinstance(b, int) and b > 0 else 0          # some exports bake in batch=8
        self.batch = self.fixed or int(os.environ.get("RERANK_BATCH", "16"))

    def scores(self, query: str, texts: list) -> list:
        import numpy as np
        pairs = [(query, re.sub(r"\s+", " ", t or "").strip()[:MAX_CHARS] or " ") for t in texts]
        out: list = []
        for s in range(0, len(pairs), self.batch):
            chunk = pairs[s:s + self.batch]
            n = len(chunk)
            if self.fixed and n < self.fixed:
                chunk = chunk + [chunk[-1]] * (self.fixed - n)
            enc = self.tok.encode_batch(chunk)
            feed = {}
            if "input_ids" in self.inputs:
                feed["input_ids"] = np.array([e.ids for e in enc], dtype=np.int64)
            if "attention_mask" in self.inputs:
                feed["attention_mask"] = np.array([e.attention_mask for e in enc], dtype=np.int64)
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
            logits = self.sess.run(None, feed)[0]
            out += [float(x) for x in np.asarray(logits).reshape(len(chunk), -1)[:n, 0]]
        return out


_LOCAL = None


def local():
    """One loaded model per process (the benchmark reranks hundreds of queries)."""
    global _LOCAL
    if _LOCAL is None:
        _LOCAL = LocalReranker() if _python_ort() else NodeReranker()
    return _LOCAL


def local_ready() -> bool:
    if not (LOCAL_DIR / LOCAL_FILE).is_file() or not (LOCAL_DIR / "tokenizer.json").is_file():
        return False
    return _python_ort() or bool(_find_node())


def rerank(query: str, results: list, top: int, engine: str = "") -> list:
    """Best first; the original rank breaks ties. Never raises: on any error the original order is kept."""
    if not results or not query:
        return results[:top]
    engine = (engine or ENGINE).lower()
    if engine == "off":
        return results[:top]
    order = ["local", "llm"] if engine == "auto" else [engine]
    if engine == "auto" and not local_ready():
        order = ["llm"]
    texts = [r.get("text", "") for r in results]
    for eng in order:
        try:
            s = local().scores(query, texts) if eng == "local" else llm_scores(query, texts)
            idx = sorted(range(len(results)), key=lambda i: (-s[i], i))
            return [results[i] for i in idx][:top]
        except Exception as e:
            print(f"rerank ({eng}): {type(e).__name__}: {e}", file=sys.stderr)
    return results[:top]


# --- download / test --------------------------------------------------------------------------------
def download() -> None:
    files = ["config.json", "tokenizer.json", "tokenizer_config.json", LOCAL_FILE]
    for f in files:
        dst = LOCAL_DIR / f
        if dst.is_file() and dst.stat().st_size > 0:
            print(f"✅ {f} ({dst.stat().st_size / 1e6:.0f} MB) already there")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_suffix(dst.suffix + ".part")
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(f"{HF}/{LOCAL_REPO}/resolve/main/{f}", headers={"Range": f"bytes={have}-"} if have else {})
        try:
            with urllib.request.urlopen(req, timeout=60) as r, open(part, "ab" if have and r.status == 206 else "wb") as w:
                total = have + int(r.headers.get("Content-Length") or 0) if r.status == 206 else int(r.headers.get("Content-Length") or 0)
                done, t0, last = (have if r.status == 206 else 0), time.time(), 0.0
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    w.write(b)
                    done += len(b)
                    if time.time() - last > 2:
                        last = time.time()
                        pct = f"{100 * done / total:.0f}%" if total else ""
                        print(f"   {f}: {done / 1e6:.0f} MB {pct}  ({done / 1e6 / max(time.time() - t0, 0.1):.1f} MB/s)", flush=True)
        except Exception as e:
            if f == "tokenizer_config.json":
                continue                       # optional
            raise SystemExit(f"❌ download of {f} failed: {type(e).__name__}: {e} – run again to resume")
        part.replace(dst)
        print(f"✅ {f} ({dst.stat().st_size / 1e6:.0f} MB)")
    print(f"📂 {LOCAL_DIR}")


def test() -> None:
    q = "How do I undo the last commit but keep the changes?"
    texts = ["git reset --soft HEAD~1 moves the branch back one commit and keeps your changes staged.",
             "Python lists are mutable sequences; use append() to add an element.",
             "git log --oneline shows a compact history of commits.",
             "Kako da poništim poslednji commit a da zadržim izmene? Koristi git reset --soft HEAD~1."]
    print(f"Engine setting: RERANK_ENGINE={ENGINE}")
    if not local_ready():
        print(f"⚪ local model: not ready ({LOCAL_DIR}) – py rerank.py --download  (needs onnxruntime or Node.js)")
    else:
        t0 = time.time()
        rr = local()
        print(f"   runs in: {'Python (onnxruntime)' if isinstance(rr, LocalReranker) else 'Node.js (transformers.js) ' + rr.node}")
        t1 = time.time()
        s = rr.scores(q, texts)
        t2 = time.time()
        many = rr.scores(q, (texts * 5)[:20])
        t3 = time.time()
        print(f"✅ local: load {t1 - t0:.1f}s · 4 passages {t2 - t1:.2f}s · 20 passages {t3 - t2:.2f}s")
        for sc, t in sorted(zip(s, texts), reverse=True):
            print(f"   {sc:7.2f}  {t[:80]}")
        good = s[0] > s[1] and s[3] > s[1]
        print("   ranking looks " + ("right ✅ (the git-reset passages are first)" if good else "WRONG ❌"))
        del many
    try:
        t0 = time.time()
        s = llm_scores(q, texts)
        print(f"✅ llm: {time.time() - t0:.1f}s · scores {s}")
    except Exception as e:
        print(f"⚪ llm: not reachable ({type(e).__name__}: {str(e)[:100]})")


def main() -> None:
    args = sys.argv[1:]
    if "--download" in args:
        return download()
    if "--test" in args:
        return test()
    if "--help" in args or "-h" in args:
        return print(__doc__)
    query = args[args.index("--query") + 1] if "--query" in args else ""
    top = int(args[args.index("--top") + 1]) if "--top" in args else 10
    engine = args[args.index("--engine") + 1] if "--engine" in args else ""
    try:
        results = json.loads(sys.stdin.buffer.read().decode("utf-8") or "[]")
    except Exception:
        results = []
    out = rerank(query, results, top, engine) if isinstance(results, list) else []
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    for _s in (sys.stderr,):
        with contextlib.suppress(Exception):
            _s.reconfigure(encoding="utf-8", errors="replace")
    if "--download" in sys.argv or "--test" in sys.argv or "--help" in sys.argv:
        with contextlib.suppress(Exception):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
