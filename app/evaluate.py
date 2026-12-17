#!/usr/bin/env python3
"""
evaluate.py – how good is search and answering on YOUR books, right now? Run it before and after every change.

  py app\\evaluate.py                  measure (first run writes the fixed question set, ~40 questions)
  py app\\evaluate.py --questions 80   more questions (the existing ones are kept, new ones are added)
  py app\\evaluate.py --answers 0      only search, no answer check (no LLM needed after the questions exist)

Measures on the REAL RAG database (read-only):
  search   – hit@1, hit@5, MRR: is the passage a question was written from found, and how high?
             without and with the reranker, English and Serbian questions
  pages    – is the page of the found passage the right page (books with page numbers)
  answers  – Qwen answers ONLY from the top 5 passages (or says NOT IN THE BOOKS); a second call judges
             whether every claim is supported by them. "Confident but unsupported" is the number to keep low.

Writes Reports\\eval_report.md (this run vs the previous one) and Reports\\eval\\history.jsonl.
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools (MCP\\runtime) → environment, before anything reads it
import contextlib
import json
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    with contextlib.suppress(Exception):
        _s.reconfigure(encoding="utf-8", errors="replace")

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))
import embedding_benchmark as EB  # noqa: E402  (MCP client, question writer, hit test)
import cite  # noqa: E402
from rerank import rerank  # noqa: E402

ROOT = EB.MCP
DOCS = EB.DOK
RAG_DB = Path(os.environ.get("RAG_DB_PATH") or ROOT / "RAG_DB")
OUT = ROOT / "Reports" / "eval"
REPORT = ROOT / "Reports" / "eval_report.md"
QFILE = OUT / "questions.json"
HIST = OUT / "history.jsonl"
NOT_FOUND = "NOT IN THE BOOKS"

ANSWER_SYS = ("You answer questions using ONLY the numbered sources below (passages from the user's books). "
              "Rules: every sentence must be supported by a source – cite it as [1], [2]; no outside knowledge; "
              f"if the sources do not contain the answer, reply exactly: {NOT_FOUND}. Be short (max 5 sentences).")
JUDGE_SYS = ("You check an answer against its sources. Reply ONLY with JSON: "
             '{"supported": true|false, "answers": true|false, "problem": "..."} – '
             "supported = every claim in the answer is stated in the sources (citations may be imperfect); "
             "answers = it actually answers the question (a 'NOT IN THE BOOKS' reply is answers=false). "
             "problem = the first unsupported claim, or empty.")


def say(t: str = "") -> None:
    print(t, flush=True)


def arg(name: str, default: int) -> int:
    a = sys.argv[1:]
    with contextlib.suppress(Exception):
        return int(a[a.index(name) + 1])
    return default


def db_books() -> list:
    """Books that are in the RAG database (RAG_DB\\_progress.json), not encyclopedia pages."""
    try:
        done = json.loads((RAG_DB / "_progress.json").read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    for rel in done:
        parts = re.split(r"[\\/]", rel)
        if any(x.startswith("_") for x in parts):
            continue
        p = DOCS.joinpath(*parts)
        if p.is_file() and 80_000 < p.stat().st_size < 3_000_000:
            out.append(p)
    return sorted(out)


def sample(books: list, n: int) -> list:
    rnd = random.Random(42)
    by_dom = {}
    for b in books:
        by_dom.setdefault(b.relative_to(DOCS).parts[0], []).append(b)
    out = []
    for dom, fs in sorted(by_dom.items()):            # every area, in proportion to its books
        k = max(1, round(n * len(fs) / len(books)))
        out += rnd.sample(fs, min(k, len(fs)))
    rnd.shuffle(out)
    return out


def model_settings() -> dict:
    m = {"MODEL_NAME": "Xenova/multilingual-e5-large", "RAG_DTYPE": "q8"}
    with contextlib.suppress(Exception):
        j = json.loads((RAG_DB / "_model.json").read_text(encoding="utf-8"))
        m.update({k: j[k] for k in m if j.get(k)})
    return m


def llm(system: str, user: str, max_tokens: int = 500) -> str:
    from rerank import _model, _post
    r = _post({"model": _model(), "temperature": 0, "max_tokens": max_tokens,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
               **config.no_think()})
    return r["choices"][0]["message"]["content"] or ""


def pct(x: float) -> str:
    return f"{100 * x:.0f}%"


def main() -> int:
    n_q = arg("--questions", 40)
    n_ans = arg("--answers", 20)
    OUT.mkdir(parents=True, exist_ok=True)
    if not RAG_DB.exists():
        say(f"❌ RAG database not found: {RAG_DB}")
        return 1

    # 1. the fixed question set (written once by the LLM, then always the same – so runs are comparable)
    allq = json.loads(QFILE.read_text(encoding="utf-8")) if QFILE.exists() else []
    if len(allq) < n_q:
        books = db_books()
        if not books:
            say("❌ No books of the RAG database found in Documents (is the database built?).")
            return 1
        say(f"📝 Writing test questions from {min(len(books), n_q)} books of the RAG database (once) …")
        allq = EB.make_questions(sample(books, min(len(books), n_q)), n_q, QFILE)
        allq = json.loads(QFILE.read_text(encoding="utf-8")) if QFILE.exists() else allq
    qs = allq[:n_q]
    for q in qs:                                       # the page each question was written from
        if "page" not in q:
            r = cite.page_for(q["rel"], q["passage"], DOCS)
            q["page"] = r.get("page") if r.get("ok") else None
    QFILE.write_text(json.dumps(allq, ensure_ascii=False, indent=1), encoding="utf-8")
    say(f"   {len(qs)} questions · {len({q['rel'] for q in qs})} books")

    # 2. search on the real database
    ms = model_settings()
    weight = os.environ.get("RAG_HYBRID_WEIGHT", "0.6")
    device = os.environ.get("RAG_DEVICE", "cpu")
    say(f"🔎 Search: {ms['MODEL_NAME']} ({ms['RAG_DTYPE']}, {device}), keyword weight {weight}")
    rag = EB.Rag(RAG_DB, ms, device, {"RAG_HYBRID_WEIGHT": weight})
    ranks = {"en": [], "sr": [], "en+rr": [], "sr+rr": []}
    pages_ok = pages_n = 0
    top5 = {}
    secs = {"search": 0.0, "rerank": 0.0}
    try:
        for i, q in enumerate(qs, 1):
            for lang in ("en", "sr"):
                t0 = time.time()
                res = rag.tool("query_documents", {"query": q[lang], "limit": 20})
                secs["search"] += time.time() - t0
                res = res if isinstance(res, list) else res.get("results", []) if isinstance(res, dict) else []
                ranks[lang].append(EB.rank_of(res, q))
                t0 = time.time()
                rr = rerank(q[lang], res, 10)
                secs["rerank"] += time.time() - t0
                ranks[lang + "+rr"].append(EB.rank_of(rr, q))
                if lang == "en":
                    top5[i] = rr[:5]
                    hit = next((r for r in rr[:5] if EB.is_hit(r, q)), None)
                    if hit and q.get("page"):
                        pages_n += 1
                        got = cite.page_for(str(hit.get("filePath", "")), hit.get("text", ""), DOCS)
                        pages_ok += int(got.get("page") is not None and abs(got["page"] - q["page"]) <= 1)
            if i % 10 == 0:
                say(f"   {i}/{len(qs)} questions")
    finally:
        rag.close()
    M = {k: EB.metrics(v) for k, v in ranks.items()}

    # 3. answers: grounded or not
    A = {}
    if n_ans > 0:
        say(f"💬 Answers: {min(n_ans, len(qs))} questions → Qwen answers from the top 5 passages, a second call checks them")
        sup = ans = nf = conf_bad = done = 0
        found_but_nf = 0
        try:
            for i, q in enumerate(qs[:n_ans], 1):
                srcs = top5.get(i, [])
                ctx = "\n\n".join(f"[{k}] {re.sub(r'<!--.*?-->', '', s.get('text', ''), flags=re.S)[:1500]}"
                                  for k, s in enumerate(srcs, 1))
                a = llm(ANSWER_SYS, f"Sources:\n{ctx}\n\nQuestion: {q['en']}")
                says_nf = NOT_FOUND.lower() in a.lower()
                j = {}
                if not says_nf:
                    with contextlib.suppress(Exception):
                        j = json.loads(re.search(r"\{.*\}", llm(JUDGE_SYS, f"Sources:\n{ctx}\n\nQuestion: {q['en']}\n\nAnswer:\n{a}",
                                                                  200), re.S).group(0))
                done += 1
                nf += says_nf
                ans += bool(j.get("answers"))
                sup += bool(j.get("supported"))
                conf_bad += int(not says_nf and not j.get("supported", False))
                found_but_nf += int(says_nf and any(EB.is_hit(s, q) for s in srcs))
                q.setdefault("last", {})["answer"] = a[:600]
                q["last"]["judge"] = j
        except Exception as e:
            say(f"   ⚠ LLM server: {type(e).__name__}: {str(e)[:150]} – answers measured for {done} questions")
        if done:
            A = {"n": done, "supported": sup / done, "answers": ans / done, "not_found": nf / done,
                 "unsupported": conf_bad / done, "missed": found_but_nf / done}

    # 4. history + report
    run = {"date": datetime.now().isoformat(timespec="seconds"), "questions": len(qs), "model": ms, "device": device,
           "weight": weight, "rerank": os.environ.get("RERANK_ENGINE", "auto"), "search": M,
           "pages": (pages_ok / pages_n) if pages_n else None, "answers": A,
           "sec_per_search": round(secs["search"] / max(1, 2 * len(qs)), 2),
           "sec_per_rerank": round(secs["rerank"] / max(1, 2 * len(qs)), 2)}
    prev = None
    if HIST.exists():
        with contextlib.suppress(Exception):
            prev = json.loads(HIST.read_text(encoding="utf-8").strip().splitlines()[-1])
    with HIST.open("a", encoding="utf-8") as f:
        f.write(json.dumps(run, ensure_ascii=False) + "\n")

    def delta(path, fmt=pct):
        cur = run
        old = prev
        for k in path:
            cur = (cur or {}).get(k) if isinstance(cur, dict) else None
            old = (old or {}).get(k) if isinstance(old, dict) else None
        if cur is None:
            return "–", ""
        d = "" if old is None else (f" ({'+' if cur - old >= 0 else ''}{100 * (cur - old):.0f})" if fmt is pct else "")
        return fmt(cur), d

    L = [f"# Search & answer quality – {run['date'][:16].replace('T', ' ')}", "",
         f"{len(qs)} fixed questions from {len({q['rel'] for q in qs})} books · {ms['MODEL_NAME']} ({ms['RAG_DTYPE']}, {device}) · "
         f"keyword weight {weight} · reranker {run['rerank']}" + (f" · compared with {prev['date'][:16].replace('T', ' ')}" if prev else ""), "",
         "## Search – is the right passage found?", "", "| | hit@1 | hit@5 | MRR |", "|---|---|---|---|"]
    for k, name in (("en", "English, search only"), ("en+rr", "English + reranker"), ("sr", "Serbian, search only"),
                    ("sr+rr", "Serbian + reranker")):
        c1, d1 = delta(("search", k, "hit1"))
        c5, d5 = delta(("search", k, "hit5"))
        cm, dm = delta(("search", k, "mrr"), lambda x: f"{x:.2f}")
        L.append(f"| {name} | {c1}{d1} | {c5}{d5} | {cm} |")
    pg, dpg = delta(("pages",))
    L += ["", f"**Page found correctly:** {pg}{dpg} of the hits in books with page numbers (±1 page).",
          f"**Time:** {run['sec_per_search']} s per search, {run['sec_per_rerank']} s per rerank.", ""]
    if A:
        rows = [("answers", "Answers the question"), ("supported", "Every claim supported by the passages"),
                ("not_found", f"Says '{NOT_FOUND}'"), ("unsupported", "⚠ Confident but NOT supported (keep low)"),
                ("missed", "Said 'not in the books' although the right passage was there")]
        L += ["## Answers – built only on the found text?", "", f"{A['n']} questions, Qwen with the top 5 passages.", "",
              "| | |", "|---|---|"] + [f"| {name} | {''.join(delta(('answers', k)))} |" for k, name in rows]
        bad = [q for q in qs[:n_ans] if q.get("last", {}).get("judge") and not q["last"]["judge"].get("supported")]
        if bad:
            L += ["", "### Examples of unsupported answers", ""]
            for q in bad[:5]:
                L += [f"- **{q['en']}** ({Path(q['rel']).stem[:60]}) – {q['last']['judge'].get('problem', '')[:200]}"]
    L += ["", "Numbers in brackets: change against the previous run (percentage points). History: Reports\\eval\\history.jsonl"]
    REPORT.write_text("\n".join(L) + "\n", encoding="utf-8")
    say("\n" + "\n".join(L))
    say(f"\nReport: {REPORT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
