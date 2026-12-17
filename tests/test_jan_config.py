import json

import move_pc

OLD = r"C:\Users\nsimic\Downloads\MCP"
PY315 = r"C:\Users\nsimic\AppData\Local\Programs\Python\Python315\python.exe"
LAPTOP = {"mcpServers": {
    "knowledge": {"command": PY315, "args": [OLD + r"\app\knowledge_mcp_server.py"],
                  "env": {"JAN_API_URL": "http://10.254.249.5:8000/v1/chat/completions"}, "type": "stdio", "active": True},
    "filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", OLD + r"\Documents"],
                   "env": {}, "type": "stdio", "active": True},
    "books": {"command": PY315, "args": [OLD + r"\app\books_mcp_server.py"],
              "env": {"JAN_API_URL": "http://10.254.249.5:8000/v1/chat/completions", "JAN_API_KEY": "real-secret"},
              "active": True, "type": "stdio"},
    "local-rag": {"command": r"C:\Users\nsimic\nodejs\node-v26.14.0-win-x64\npx.cmd", "args": ["-y", "mcp-local-rag@0.23.5"],
                  "env": {"BASE_DIR": OLD + r"\Documents", "DB_PATH": OLD + r"\RAG_DB", "CACHE_DIR": OLD + r"\Models",
                          "MODEL_NAME": "Xenova/multilingual-e5-large", "RAG_DTYPE": "q8", "RAG_HYBRID_WEIGHT": "0.8",
                          "RAG_RERANK_CMD": PY315 + " " + OLD + r"\app\rerank.py --query {query} --top {top}",
                          "RAG_RERANK_TIMEOUT_MS": "30000"}, "type": "stdio", "active": True},
    "sequential-thinking": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"], "env": {}, "active": True},
    "serper": {"command": "npx", "args": ["-y", "serper-search-scrape-mcp-server"], "env": {"SERPER_API_KEY": "abc123secret"}, "active": True},
}, "mcpSettings": {"toolCallTimeoutSeconds": 300}}


def test_mask_secrets_never_keeps_keys():
    masked, found = move_pc.mask_secrets(LAPTOP)
    text = json.dumps(masked)
    assert "abc123secret" not in text and "real-secret" not in text
    assert sorted(found) == ["books: JAN_API_KEY", "serper: SERPER_API_KEY"]
    assert LAPTOP["mcpServers"]["serper"]["env"]["SERPER_API_KEY"] == "abc123secret"     # original untouched


def test_new_computer_gets_new_paths_and_old_servers(tmp_path, monkeypatch):
    root = tmp_path / "LocalRAG"
    monkeypatch.setattr(move_pc, "ROOT", root)
    monkeypatch.setattr(move_pc, "APP", root / "app")
    monkeypatch.setattr(move_pc, "RAG_DB", root / "RAG_DB")
    monkeypatch.setattr(move_pc, "MODELS", root / "Models")
    monkeypatch.setattr(move_pc, "find_npx", lambda: r"C:\Program Files\nodejs\npx.cmd")
    monkeypatch.setattr(move_pc.sys, "executable", r"C:\Python313\python.exe")
    monkeypatch.setenv("JAN_API_URL", "http://10.254.249.12:8000/v1/chat/completions")
    monkeypatch.setenv("JAN_MODEL", "qwen4-35b-a3b")
    monkeypatch.delenv("RAG_DEVICE", raising=False)
    saved, _ = move_pc.mask_secrets(LAPTOP)
    fresh = {"mcpServers": {"Jan Browser MCP": {"command": "npx", "args": ["-y", "search-mcp-server@latest"], "active": True}}}
    cfg, notes = move_pc.build_jan_config(fresh, saved)
    s = cfg["mcpServers"]
    text = json.dumps(cfg)
    assert OLD.replace("\\", "\\\\") not in text and "Python315" not in text       # no old path anywhere in LocalRAG servers
    assert s["books"]["command"] == r"C:\Python313\python.exe"
    assert s["books"]["env"] == {"JAN_API_URL": "http://10.254.249.12:8000/v1/chat/completions", "JAN_MODEL": "qwen4-35b-a3b"}
    lr = s["local-rag"]["env"]
    assert lr["DB_PATH"] == str(root / "RAG_DB") and lr["RAG_HYBRID_WEIGHT"] == "0.8"    # tuned value kept
    assert lr["RAG_RERANK_CMD"].startswith(r"C:\Python313\python.exe ") and "--query {query} --top {top}" in lr["RAG_RERANK_CMD"]
    assert s["local-rag"]["command"] == r"C:\Program Files\nodejs\npx.cmd"
    assert s["filesystem"]["args"][-1] == str(root / "Documents")
    assert "Jan Browser MCP" in s and "sequential-thinking" in s                    # this PC's + old PC's servers
    assert s["serper"]["active"] is False and s["serper"]["env"]["SERPER_API_KEY"] == move_pc.HIDDEN
    assert "JAN_API_KEY" not in s["books"]["env"]                                     # placeholder never written
    assert any("serper" in n and "SERPER_API_KEY" in n for n in notes)
    assert cfg["mcpSettings"]["toolCallTimeoutSeconds"] == 300


def test_existing_names_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(move_pc, "ROOT", tmp_path)
    cur = {"mcpServers": {"Moje knjige": {"command": "py", "args": [r"D:\x\app\books_mcp_server.py"], "active": False}}}
    cfg, _ = move_pc.build_jan_config(cur, None)
    assert "Moje knjige" in cfg["mcpServers"] and "books" not in cfg["mcpServers"]
    assert cfg["mcpServers"]["Moje knjige"]["active"] is False
    assert set(cfg["mcpServers"]) == {"Moje knjige", "knowledge", "local-rag", "filesystem"}
