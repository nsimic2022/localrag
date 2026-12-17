import json
import sys
import types

import pytest

import cite
import hardware


def hw(gpus, ram=32, threads=16, docling=False, torch_cuda=False, settings=None):
    return {"computer": "t", "os": "Windows 11", "python": "3.12.8", "cpu": {"name": "x", "cores": 8, "threads": threads},
            "ram_gb": ram, "gpus": gpus, "disk_free_gb": 500, "torch": {"installed": torch_cuda, "cuda": torch_cuda},
            "docling": docling, "onnxruntime": True, "settings": settings or {"RAG_DEVICE": "", "PDF_ENGINE": ""}}


def verdicts(h):
    return {o["id"]: o["verdict"] for o in hardware.options(h)}


NV16 = {"name": "NVIDIA GeForce RTX 4080", "vendor": "nvidia", "vram_gb": 16, "dedicated": True, "cuda": True}
IGPU = {"name": "Intel(R) UHD Graphics", "vendor": "intel", "vram_gb": 0.1, "dedicated": False, "cuda": False}


def test_strong_nvidia_card(monkeypatch):
    monkeypatch.setattr(hardware, "PY", (3, 12))
    v = verdicts(hw([IGPU, NV16]))
    assert v["embed_gpu"] == "yes" and v["docling"] == "yes" and v["local_llm"] == "yes"


def test_laptop_without_gpu(monkeypatch):
    monkeypatch.setattr(hardware, "PY", (3, 12))
    v = verdicts(hw([IGPU], ram=16, threads=8))
    assert v["embed_gpu"] == "slow" and v["docling"] == "slow" and v["local_llm"] == "no"
    assert verdicts(hw([], ram=8, threads=4))["docling"] == "no"


def test_python_315_blocks_docling(monkeypatch):
    monkeypatch.setattr(hardware, "PY", (3, 15))
    assert verdicts(hw([NV16]))["docling"] == "no"


def test_settings_already_on(monkeypatch):
    monkeypatch.setattr(hardware, "PY", (3, 12))
    v = verdicts(hw([NV16], docling=True, torch_cuda=True, settings={"RAG_DEVICE": "dml", "PDF_ENGINE": "docling"}))
    assert v["embed_gpu"] == "on" and v["docling"] == "on"
    assert "✅" in hardware.report(hw([NV16]), hardware.options(hw([NV16])))


BOOK = ("# Encyclopedia\n\n<!-- page 1 -->\nIntro.\n\n<!-- page 2 -->\n## Head and Shoulders\n"
        "The head-and-shoulders top is a **bearish** reversal pattern with a failure rate of 7 percent.\n\n"
        "<!-- page 3 -->\n## Double Bottoms\nAdam and Eve double bottoms rise 40 percent on average after the breakout.\n")


@pytest.fixture
def docs(tmp_path):
    (tmp_path / "Forex").mkdir()
    (tmp_path / "Forex" / "Bulkowski_Encyclopedia.md").write_text(BOOK, encoding="utf-8")
    return tmp_path


def test_cite_exact_from_old_computer_path(docs):
    r = cite.page_for(r"C:\Users\x\Downloads\MCP\Documents\Forex\Bulkowski_Encyclopedia.md",
                      "The head-and-shoulders top is a bearish reversal pattern with a failure rate", docs)
    assert r["ok"] and r["page"] == 2 and r["pages"] == 3 and r["heading"] == "Head and Shoulders" and r["how"] == "exact"


def test_cite_best_match_and_missing(docs):
    r = cite.page_for("bulkowski", "double bottoms rise average percent breakout Adam Eve", docs)
    assert r["page"] == 3 and r["heading"] == "Double Bottoms"
    assert not cite.page_for("nothing here", "x", docs)["ok"]
    assert "page 2 of 3" in cite.cite_text(cite.page_for("Bulkowski", "head-and-shoulders top is a bearish reversal", docs))


def test_docling_converter_keeps_page_markers(tmp_path, monkeypatch):
    import fitz

    import books_mcp_server as B
    pdf = tmp_path / "t.pdf"
    d = fitz.open()
    for _ in range(3):
        d.new_page()
    d.save(str(pdf))

    class Doc:
        def __init__(self, a, b):
            self.pages = {n: None for n in range(a, b + 1)}

        def export_to_markdown(self, page_no, **kw):
            return f"| a | b |\n|---|---|\n| page {page_no} table | {page_no} |"

    class Conv:
        calls = []

        def convert(self, src, page_range):
            Conv.calls.append(page_range)
            return types.SimpleNamespace(document=Doc(*page_range))

    monkeypatch.setattr(B, "_docling", lambda: Conv())
    monkeypatch.setattr(B, "DOCLING_BATCH", 2)
    res = B.ConversionResult(filename="t.pdf")
    out = tmp_path / "t.md"
    B.DoclingConverter().convert(pdf, out, "text", res)
    t = out.read_text(encoding="utf-8")
    assert Conv.calls == [(1, 2), (3, 3)] and res.engine == "docling" and res.pages == 3
    assert "<!-- page 3 -->\n| a | b |" in t and "with Docling" in t


def test_evaluate_with_fake_search_and_llm(tmp_path, monkeypatch):
    import embedding_benchmark as EB
    import evaluate as E
    docs = tmp_path / "Documents" / "Forex"
    docs.mkdir(parents=True)
    (docs / "Bulkowski_Encyclopedia.md").write_text(BOOK, encoding="utf-8")
    passage = "The head-and-shoulders top is a bearish reversal pattern with a failure rate of 7 percent."
    out = tmp_path / "Reports" / "eval"
    out.mkdir(parents=True)
    (out / "questions.json").write_text(json.dumps([{"file": "Bulkowski_Encyclopedia.md", "rel": "Forex/Bulkowski_Encyclopedia.md",
                                                     "passage": passage, "en": "failure rate of head and shoulders top?",
                                                     "sr": "stopa neuspeha?"}]), encoding="utf-8")
    (tmp_path / "RAG_DB").mkdir()
    for k, v in {"ROOT": tmp_path, "DOCS": tmp_path / "Documents", "RAG_DB": tmp_path / "RAG_DB", "OUT": out,
                 "REPORT": tmp_path / "Reports" / "eval_report.md", "QFILE": out / "questions.json",
                 "HIST": out / "history.jsonl"}.items():
        monkeypatch.setattr(E, k, v)

    hit = {"filePath": str(docs / "Bulkowski_Encyclopedia.md"), "text": passage}
    other = {"filePath": "x.md", "text": "something else entirely"}

    class FakeRag:
        def __init__(self, *a, **k):
            pass

        def tool(self, name, args, timeout=0):
            return [other, hit]

        def close(self):
            pass

    monkeypatch.setattr(EB, "Rag", FakeRag)
    monkeypatch.setattr(E, "rerank", lambda q, res, top: list(reversed(res))[:top])
    answers = iter(["A failure rate of 7 percent [1].", '{"supported": true, "answers": true, "problem": ""}'])
    monkeypatch.setattr(E, "llm", lambda s, u, m=500: next(answers))
    monkeypatch.setattr(sys, "argv", ["evaluate.py", "--questions", "1", "--answers", "1"])
    assert E.main() == 0
    rep = (tmp_path / "Reports" / "eval_report.md").read_text(encoding="utf-8")
    assert "| English, search only | 0% | 100% |" in rep and "| English + reranker | 100% | 100% |" in rep
    assert "Page found correctly:** 100%" in rep and "| Every claim supported by the passages | 100% |" in rep
    assert json.loads((out / "history.jsonl").read_text().splitlines()[-1])["answers"]["supported"] == 1.0
    assert json.loads((out / "questions.json").read_text())[0]["page"] == 2


def test_destileria_sources_line_with_pages():
    import destileria as D
    it = {"origin": "books", "sources": [{"book": "Forex/Bulkowski_Encyclopedia.md", "chunk": "c1", "page": 12},
                                         {"book": "Forex/Murphy_Technical.md", "chunk": "c2"}]}
    D.PAGE_OF["c2"] = 40
    assert D.sources_line(it) == "Bulkowski Encyclopedia p. 12 · Murphy Technical p. 40"
