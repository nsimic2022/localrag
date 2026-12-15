"""rerank.py with a tiny stand-in cross-encoder: same inputs/outputs as bge-reranker-v2-m3 (ONNX), built here."""
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

onnx = pytest.importorskip("onnx")
pytest.importorskip("onnxruntime")
tokenizers = pytest.importorskip("tokenizers")

APP = Path(__file__).resolve().parents[1] / "app"
GOOD = {"git": 1.0, "reset": 1.0, "undo": 0.5, "commit": 0.5}


def _build(folder: Path, batch) -> None:
    from onnx import TensorProto, helper
    from tokenizers import Tokenizer, models, pre_tokenizers, processors
    words = ["<s>", "<pad>", "</s>", "<unk>", "git", "reset", "undo", "commit", "python", "list", "append", "log",
             "how", "do", "i", "the", "last", "keep", "changes", "soft", "head~1"]
    vocab = {w: i for i, w in enumerate(words)}
    tok = Tokenizer(models.WordLevel(vocab, unk_token="<unk>"))
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    tok.post_processor = processors.RobertaProcessing(("</s>", 2), ("<s>", 0))
    folder.mkdir(parents=True, exist_ok=True)
    tok.save(str(folder / "tokenizer.json"))
    w = [[GOOD.get(x, 0.0)] for x in words]
    b = batch if batch else "batch"
    g = helper.make_graph(
        [helper.make_node("Gather", ["W", "input_ids"], ["e"]),
         helper.make_node("Cast", ["attention_mask"], ["mf"], to=TensorProto.FLOAT),
         helper.make_node("Unsqueeze", ["mf", "ax2"], ["m3"]),
         helper.make_node("Mul", ["e", "m3"], ["em"]),
         helper.make_node("ReduceSum", ["em", "ax1"], ["logits"], keepdims=0)],
        "tiny_reranker",
        [helper.make_tensor_value_info("input_ids", TensorProto.INT64, [b, "seq"]),
         helper.make_tensor_value_info("attention_mask", TensorProto.INT64, [b, "seq"])],
        [helper.make_tensor_value_info("logits", TensorProto.FLOAT, [b, 1])],
        [helper.make_tensor("W", TensorProto.FLOAT, [len(words), 1], [v[0] for v in w]),
         helper.make_tensor("ax1", TensorProto.INT64, [1], [1]),
         helper.make_tensor("ax2", TensorProto.INT64, [1], [2])])
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13)])
    m.ir_version = 8
    (folder / "onnx").mkdir(exist_ok=True)
    onnx.save(m, str(folder / "onnx" / "model_quantized.onnx"))
    (folder / "config.json").write_text(json.dumps({"model_type": "xlm-roberta", "num_labels": 1,
                                                     "architectures": ["XLMRobertaForSequenceClassification"]}))
    (folder / "tokenizer_config.json").write_text(json.dumps({
        "tokenizer_class": "XLMRobertaTokenizer", "model_max_length": 512, "pad_token": "<pad>", "bos_token": "<s>",
        "eos_token": "</s>", "unk_token": "<unk>", "cls_token": "<s>", "sep_token": "</s>"}))


RESULTS = [{"filePath": "a.md", "chunkIndex": 0, "text": "python list append"},
           {"filePath": "b.md", "chunkIndex": 1, "text": "git log"},
           {"filePath": "c.md", "chunkIndex": 2, "text": "git reset soft head~1 keep changes"}]


@pytest.fixture(params=[None, 8], ids=["dynamic-batch", "static-batch-8"])
def rr(tmp_path, monkeypatch, request):
    _build(tmp_path / "onnx-community" / "bge-reranker-v2-m3-ONNX", request.param)
    monkeypatch.setenv("RAG_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("RERANK_ENGINE", "auto")
    monkeypatch.setenv("JAN_API_URL", "http://127.0.0.1:9/v1/chat/completions")   # nothing listens there
    sys.path.insert(0, str(APP))
    import rerank
    return importlib.reload(rerank), tmp_path


def test_local_reranker_orders_by_relevance(rr):
    rerank, _ = rr
    assert rerank.local_ready()
    out = rerank.rerank("how do i undo the last commit", RESULTS, 2)
    assert [r["filePath"] for r in out] == ["c.md", "b.md"]


def test_many_passages_in_batches(rr):
    rerank, _ = rr
    many = [dict(r, chunkIndex=i) for i, r in enumerate(RESULTS * 7)]          # 21 > batch size
    s = rerank.local().scores("git reset", [r["text"] for r in many])
    assert len(s) == 21 and s[2] == max(s) and s[0] == min(s)


def test_off_and_broken_model_keep_original_order(rr):
    rerank, tmp = rr
    assert rerank.rerank("git reset", RESULTS, 3, "off") == RESULTS
    (tmp / "onnx-community" / "bge-reranker-v2-m3-ONNX" / "onnx" / "model_quantized.onnx").write_bytes(b"broken")
    importlib.reload(rerank)
    assert rerank.rerank("git reset", RESULTS, 3, "local") == RESULTS      # error → original order, no crash


def test_command_line_like_mcp_local_rag(rr):
    _, tmp = rr
    env = {**os.environ, "RAG_CACHE_DIR": str(tmp), "JAN_API_URL": "http://127.0.0.1:9/v1/chat/completions"}
    p = subprocess.run([sys.executable, str(APP / "rerank.py"), "--query", "git reset", "--top", "1"],
                       input=json.dumps(RESULTS).encode(), capture_output=True, env=env, timeout=60)
    assert p.returncode == 0
    assert [r["filePath"] for r in json.loads(p.stdout)] == ["c.md"]


@pytest.mark.skipif(not os.environ.get("TRANSFORMERS_JS"), reason="set TRANSFORMERS_JS to test the Node.js path")
def test_node_path_gives_same_order(rr, monkeypatch):
    rerank, _ = rr
    monkeypatch.setenv("RERANK_OFFLINE", "1")
    monkeypatch.setattr(rerank, "_python_ort", lambda: False)
    rerank._LOCAL = None
    assert isinstance(rerank.local(), rerank.NodeReranker)
    out = rerank.rerank("how do i undo the last commit", RESULTS * 4, 3)     # 12 passages = 2 batches of 8
    assert out[0]["filePath"] == "c.md"
    s = rerank.local().scores("git reset", [r["text"] for r in RESULTS])
    assert s[2] > s[1] > s[0]
