#!/usr/bin/env python3
"""rerank_qwen.py – kept so existing Jan settings keep working. The code now lives in rerank.py
(local bge-reranker-v2-m3 first, the LLM server as fallback). Point RAG_RERANK_CMD at rerank.py for new setups."""
from rerank import _post, llm_scores, main, qwen_scores, rerank  # noqa: F401

MODEL = ""          # the benchmark imports this name; rerank._model() picks the server's model

if __name__ == "__main__":
    main()
