#!/usr/bin/env python3
"""
rerank_qwen.py – an LLM (Qwen by default) re-orders RAG search results by real relevance.

mcp-local-rag calls it for every query_documents search when this is set (Jan → Local-Rag → Env):
    RAG_RERANK_CMD        = C:\\...\\python.exe C:\\LocalRAG\\app\\rerank_qwen.py --query {query} --top {top}
    RAG_RERANK_TIMEOUT_MS = 30000
    JAN_API_URL / JAN_MODEL  (same as for the other tools)

stdin : JSON array of results (filePath, chunkIndex, text, score, fileTitle, images, …)
stdout: the same objects, best first, at most --top of them.
If the LLM is not reachable the original order is returned – search keeps working.
Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request

API = os.environ.get("JAN_API_URL", "http://127.0.0.1:1337/v1/chat/completions")
MODEL = os.environ.get("JAN_MODEL", "")             # empty = first model the server lists
KEY = os.environ.get("JAN_API_KEY", "")
MAX_CHARS = int(os.environ.get("RERANK_MAX_CHARS", "900"))      # per passage sent to Qwen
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


def qwen_scores(query: str, texts: list) -> list:
    """Relevance 0–10 for each text (same order). Raises on any problem."""
    parts = []
    for i, t in enumerate(texts):
        t = re.sub(r"\s+", " ", t or "").strip()[:MAX_CHARS]
        parts.append(f"[{i}] {t}")
    user = f"QUESTION: {query}\n\nPASSAGES:\n" + "\n\n".join(parts)
    res = _post({"model": _model(), "temperature": 0, "max_tokens": 400,
                 "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                 "chat_template_kwargs": {"enable_thinking": False}})
    txt = res["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", txt, re.S)
    scores = json.loads(m.group(0))["scores"] if m else re.findall(r"\d+", txt)
    scores = [float(x) for x in scores]
    if len(scores) != len(texts):
        raise ValueError(f"expected {len(texts)} scores, got {len(scores)}")
    return scores


def rerank(query: str, results: list, top: int) -> list:
    """Best first; original rank breaks ties. Falls back to the original order on error."""
    if not results:
        return results
    try:
        s = qwen_scores(query, [r.get("text", "") for r in results])
    except Exception as e:                       # server off, timeout, bad JSON → keep search working
        print(f"rerank_qwen: {type(e).__name__}: {e}", file=sys.stderr)
        return results[:top]
    order = sorted(range(len(results)), key=lambda i: (-s[i], i))
    return [results[i] for i in order][:top]


def main() -> None:
    args = sys.argv[1:]
    query = args[args.index("--query") + 1] if "--query" in args else ""
    top = int(args[args.index("--top") + 1]) if "--top" in args else 10
    try:
        results = json.loads(sys.stdin.buffer.read().decode("utf-8") or "[]")
    except Exception:
        results = []
    out = rerank(query, results, top) if isinstance(results, list) else []
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
