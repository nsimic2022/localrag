import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import config
import settings_api


def test_defaults_and_relative_paths(monkeypatch):
    env = config.env_for()
    assert env["RAG_HYBRID_WEIGHT"] == "0.6" and env["PDF_ENGINE"] == "standard"
    assert env["OUTPUT_DIR"] == str(config.ROOT / "Documents") and env["BASE_DIR"] == env["OUTPUT_DIR"]
    d = config.load()
    d["values"]["OUTPUT_DIR"] = str(config.ROOT / "Books_md")
    config.save(d)
    saved = json.loads(config.SETTINGS_FILE.read_text(encoding="utf-8"))
    assert saved["values"]["OUTPUT_DIR"] == "Books_md"                  # stored relative: the folder can move
    assert config.env_for()["OUTPUT_DIR"] == str(config.ROOT / "Books_md")


def test_priority_panel_over_environment_over_default(monkeypatch):
    monkeypatch.setenv("DISTILL_PARALLEL", "3")
    monkeypatch.setenv("SREDI_PARALLEL", "9")                            # old Serbian name still read
    assert config.env_for()["DISTILL_PARALLEL"] == "3" and config.env_for()["CLEAN_PARALLEL"] == "9"
    settings_api.save({"values": {"DISTILL_PARALLEL": "12"}})
    assert config.env_for()["DISTILL_PARALLEL"] == "12"
    settings_api.save({"values": {"DISTILL_PARALLEL": ""}})             # cleared → back to environment
    assert config.env_for()["DISTILL_PARALLEL"] == "3"


def test_apply_does_not_treat_its_own_values_as_setx(monkeypatch):
    settings_api.save({"values": {"DISTILL_GLEAN": "0"}})
    assert os.environ["DISTILL_GLEAN"] == "0"
    settings_api.save({"values": {"DISTILL_GLEAN": ""}})
    assert os.environ["DISTILL_GLEAN"] == "1"                            # default again, not the old applied value


@pytest.mark.parametrize("key,val,ok", [("RAG_HYBRID_WEIGHT", "1.5", False), ("RAG_HYBRID_WEIGHT", "0.3", True),
                                        ("DISTILL_PARALLEL", "x", False), ("PDF_ENGINE", "magic", False),
                                        ("IGNORE_PATHS", '["**/_x/**"]', True), ("IGNORE_PATHS", "_x", False),
                                        ("OCR_LANG", "a\nb", False)])
def test_validation(key, val, ok):
    assert (config.validate(key, val) == "") is ok


def test_save_rejects_bad_values_and_reports_restart():
    with pytest.raises(ValueError, match="between 0 and 1"):
        settings_api.save({"values": {"RAG_HYBRID_WEIGHT": "7"}})
    r = settings_api.save({"values": {"RAG_HYBRID_WEIGHT": "0.4", "RAG_DTYPE": "fp16"}})
    assert r["restart"] == ["chat"] and r["rebuild"] == ["Model precision ⚠"]


def test_llm_profiles_and_secret_key_never_in_settings():
    prof = {"id": "dc", "name": "Data centre", "kind": "datacenter", "url": "http://10.254.249.12:8000/v1/chat/completions",
            "model": "qwen4-35b-a3b"}
    settings_api.save({"llm": {"active": "dc", "profiles": [prof]}, "keys": {"dc": "sk-test-123"}})
    assert "sk-test-123" not in config.SETTINGS_FILE.read_text(encoding="utf-8")
    assert "sk-test-123" not in config.SECRETS_FILE.read_text(encoding="latin-1")      # not readable as plain text
    env = config.env_for()
    assert env["JAN_API_URL"] == "http://10.254.249.12:8000/v1/chat/completions" and env["JAN_API_KEY"] == "sk-test-123"
    assert env["LLM_MODEL"] == "qwen4-35b-a3b" and env["LLM_NO_THINK"] == "1"
    desc = config.describe()
    assert desc["llm"]["profiles"][0]["has_key"] is True and "sk-test" not in json.dumps(desc)
    settings_api.save({"llm": {"active": "dc", "profiles": [prof]}, "keys": {"dc": ""}})       # remove the key
    assert "JAN_API_KEY" not in config.env_for()
    with pytest.raises(ValueError, match="http"):
        settings_api.save({"llm": {"active": "x", "profiles": [{"id": "x", "url": "ftp://bad"}]}})


def test_migration_from_panel_settings(tmp_path, monkeypatch):
    app = tmp_path / "app"
    app.mkdir()
    (app / "panel_settings.json").write_text(json.dumps({"JAN_API_URL": "http://10.254.249.5:8000/v1/chat/completions",
                                                         "JAN_MODEL": "qwen3.6-35b-a3b", "RAG_DEVICE": "dml"}))
    monkeypatch.setattr(config, "APP", app)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    config.SETTINGS_FILE.unlink()
    d = config.load()
    assert d["values"]["RAG_DEVICE"] == "dml"
    assert d["llm"]["profiles"][0] == {"id": "imported", "name": "LLM server (from earlier settings)", "kind": "openai",
                                       "url": "http://10.254.249.5:8000/v1", "model": "qwen3.6-35b-a3b"}


class _LLM(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _auth(self):
        if self.headers.get("Authorization") != "Bearer good":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":"Unauthorized"}')
            return False
        return True

    def do_GET(self):
        if self._auth():
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"id": "qwen4-35b-a3b"}]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not self._auth():
            return
        if "chat_template_kwargs" in body and self.server.strict:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"error":"unknown field"}')
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"choices": [{"message": {"content": "<think>x</think>OK"}}]}).encode())


@pytest.fixture
def llm_server():
    srv = HTTPServer(("127.0.0.1", 0), _LLM)
    srv.strict = False
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def test_llm_test_and_models(llm_server):
    url = f"http://127.0.0.1:{llm_server.server_port}/v1"
    p = {"id": "t", "name": "t", "kind": "openai", "url": url}
    bad = settings_api.llm_test(p, "wrong")
    assert not bad["ok"] and "API key" in bad["error"]
    assert settings_api.llm_models(p, "good") == {"ok": True, "models": ["qwen4-35b-a3b"]}
    r = settings_api.llm_test(p, "good")
    assert r["ok"] and r["reply"] == "OK" and r["model"] == "qwen4-35b-a3b" and not r["note"]
    llm_server.strict = True                                              # e.g. OpenAI: refuses unknown fields
    r = settings_api.llm_test(p, "good")
    assert r["ok"] and "thinking" in r["note"]
    assert not settings_api.llm_test({**p, "url": "http://127.0.0.1:9/v1"}, "good")["ok"]
