import json

import clients
import config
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


def test_roles_old_and_new_style():
    roles = {n: clients.role(s) for n, s in LAPTOP["mcpServers"].items()}
    assert roles == {"knowledge": "knowledge", "filesystem": "filesystem", "books": "books", "local-rag": "local-rag",
                     "sequential-thinking": "", "serper": ""}
    assert {clients.role(s) for s in clients.servers().values()} == {"books", "knowledge", "local-rag", "filesystem"}


def test_new_computer_gets_plain_python_entries(monkeypatch):
    monkeypatch.setattr(config, "python_exe", lambda values=None: r"E:\LocalRAG\runtime\python\cpython-3.12\python.exe")
    saved, _ = move_pc.mask_secrets(LAPTOP)
    fresh = {"mcpServers": {"Jan Browser MCP": {"command": "npx", "args": ["-y", "search-mcp-server@latest"], "active": True}}}
    cfg, notes = move_pc.build_jan_config(fresh, saved)
    s = cfg["mcpServers"]
    py = r"E:\LocalRAG\runtime\python\cpython-3.12\python.exe"
    assert s["books"] == {"command": py, "args": [str(clients.APP / "books_mcp_server.py")], "env": {"PYTHONIOENCODING": "utf-8"},
                          "type": "stdio", "active": True}
    assert s["local-rag"]["args"] == [str(clients.APP / "mcp_launch.py"), "local-rag"]
    assert s["filesystem"]["args"] == [str(clients.APP / "mcp_launch.py"), "filesystem"]
    text = json.dumps({k: s[k] for k in ("books", "knowledge", "local-rag", "filesystem")})
    assert "Python315" not in text and "JAN_" not in text and "RAG_" not in text      # no settings, no keys in the app
    assert "Jan Browser MCP" in s and "sequential-thinking" in s
    assert s["serper"]["active"] is False and s["serper"]["env"]["SERPER_API_KEY"] == move_pc.HIDDEN
    assert cfg["mcpSettings"]["toolCallTimeoutSeconds"] == 300
    assert any("SERPER_API_KEY" in n for n in notes)


def test_adopt_moves_old_values_into_settings():
    took = clients.adopt(LAPTOP)
    d = config.load()
    assert d["values"]["RAG_HYBRID_WEIGHT"] == "0.8"
    assert "RAG_DTYPE" not in d["values"]                                     # same as default: not copied
    assert d["llm"]["profiles"][0]["url"] == "http://10.254.249.5:8000/v1" and d["llm"]["active"] == "imported"
    assert any("RAG_HYBRID_WEIGHT" in t for t in took)
    assert clients.adopt(LAPTOP) == [] or all("LLM" not in t for t in clients.adopt(LAPTOP))


def test_write_claude_desktop_keeps_other_servers(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    f = tmp_path / "Claude" / "claude_desktop_config.json"
    f.parent.mkdir()
    f.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "globalShortcut": "Ctrl+Space"}), encoding="utf-8")
    assert clients.write("claude") == 0
    cfg = json.loads(f.read_text(encoding="utf-8"))
    assert set(cfg["mcpServers"]) == {"other", "books", "knowledge", "local-rag", "filesystem"}
    assert cfg["globalShortcut"] == "Ctrl+Space" and "type" not in cfg["mcpServers"]["books"]
    assert len(list(f.parent.glob("claude_desktop_config.before_localrag_*.json"))) == 1
    st = {c["id"]: c for c in clients.status()}
    assert st["claude"]["ok"] is True and st["jan"]["ok"] is False


def test_existing_names_are_kept():
    cur = {"mcpServers": {"Moje knjige": {"command": "py", "args": [r"D:\x\app\books_mcp_server.py"], "active": False},
                          "books2": {"command": "py", "args": [r"D:\y\app\books_mcp_server.py"]}}}
    cfg, notes = clients.merge(cur, "jan")
    assert "Moje knjige" in cfg["mcpServers"] and "books" not in cfg["mcpServers"] and "books2" not in cfg["mcpServers"]
    assert cfg["mcpServers"]["Moje knjige"]["active"] is False
    assert set(cfg["mcpServers"]) == {"Moje knjige", "knowledge", "local-rag", "filesystem"}
    assert any("duplicate" in n for n in notes)
