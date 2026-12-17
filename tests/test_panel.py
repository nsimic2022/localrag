"""Starts the real panel in a throw-away project folder and talks to it over HTTP."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def panel(tmp_path_factory):
    root = tmp_path_factory.mktemp("LocalRAG")
    shutil.copytree(APP, root / "app", ignore=shutil.ignore_patterns("__pycache__", "panel_settings.json"))
    (root / "Input_Books" / "Python").mkdir(parents=True)
    (root / "Documents" / "Python").mkdir(parents=True)
    (root / "Documents" / "Python" / "book.md").write_text("<!-- cleaned: v7 -->\n# Book\n", encoding="utf-8")
    port = _free_port()
    env = {**os.environ, "MCP_PANEL_PORT": str(port), "MCP_NO_BROWSER": "1", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen([sys.executable, str(root / "app" / "MCP_Panel.py")], cwd=root / "app", env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/api/meta", timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    yield base, root
    proc.terminate()
    proc.wait(10)


def _get(url, headers=None):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=30) as r:
        return json.loads(r.read())


def _post(url, body, headers=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def test_meta_and_status(panel):
    base, _ = panel
    meta = _get(base + "/api/meta")
    assert "Python" in meta["domains"] and "pending" in meta["actions"]
    assert "trading" in meta["profiles"] and "profile" in meta["actions"]["d_try"]["params"]
    st = _get(base + "/api/status")
    assert st["md_total"] == 1


def test_job_runs_and_is_logged(panel):
    base, root = panel
    jid = _post(base + "/api/run", {"action": "pending", "params": {}})["id"]
    for _ in range(300):
        if not _get(base + "/api/job").get("running"):
            break
        time.sleep(0.1)
    assert (root / "Logs" / "jobs" / f"{jid}.txt").is_file()
    assert any(h["id"] == jid for h in _get(base + "/api/history"))


def test_other_websites_are_refused(panel):
    base, _ = panel
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(base + "/api/run", {"action": "pending"}, {"Origin": "https://evil.example"})
    assert e.value.code == 403
    req = urllib.request.Request(base + "/api/run", data=b'{"action":"pending"}', method="POST",
                                 headers={"Content-Type": "text/plain"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=10)
    assert e.value.code == 415
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(base + "/api/status", {"Host": "attacker.example"})
    assert e.value.code == 403


def test_files_outside_project_are_not_served(panel):
    base, _ = panel
    with urllib.request.urlopen(base + "/api/file?path=../../etc/passwd", timeout=10) as r:
        assert "does not exist" in r.read().decode()


def test_new_area_and_mind_map_routes(panel):
    base, root = panel
    meta = _get(base + "/api/meta")
    assert meta["actions"]["new_area"]["params"] == ["name", "newprofile"]
    assert meta["actions"]["d_mindmap"]["open"].startswith("/view/mindmap")
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(base + "/api/run", {"action": "new_area", "params": {"name": "../evil"}})
    assert e.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(base + "/view/mindmap?domain=Python", timeout=10)
    assert e.value.code == 404
    (root / "Documents" / "_Destileria" / "Python").mkdir(parents=True)
    (root / "Documents" / "_Destileria" / "Python" / "mindmap.html").write_text("<html>map</html>", encoding="utf-8")
    with urllib.request.urlopen(base + "/view/mindmap?domain=Python", timeout=10) as r:
        assert r.headers["Content-Type"].startswith("text/html") and b"map" in r.read()


def test_app_page_status_areas_and_quality(panel):
    base, root = panel
    with urllib.request.urlopen(base + "/", timeout=10) as r:
        html = r.read().decode()
    assert "LocalRAG" in html and "vSettings" in html and "openDup" in html
    st = _get(base + "/api/status?refresh=1")
    assert {"books", "cleaned", "rag", "chunks", "distilled", "review"} <= set(st["totals"])
    assert any(a["name"] == "Python" for a in st["areas"])
    ev = root / "Reports" / "eval"
    ev.mkdir(parents=True, exist_ok=True)
    (ev / "history.jsonl").write_text('{"date": "2026-12-17T10:00:00", "search": {"en+rr": {"hit5": 0.8}}}\n', encoding="utf-8")
    assert _get(base + "/api/eval")["history"][0]["search"]["en+rr"]["hit5"] == 0.8
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(base + "/api/search", {"q": "  "})
    assert e.value.code == 400
    cfg = _get(base + "/api/config")
    assert any(g["id"] == "rag" for g in cfg["groups"]) and "secret" not in json.dumps(cfg).lower().replace("secrets_unreadable", "")
