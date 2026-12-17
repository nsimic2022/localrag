#!/usr/bin/env python3
"""
clients.py – connects chat apps to LocalRAG with one click: Jan, Claude Desktop, Cherry Studio.

  py app\\clients.py status                 JSON: is the app there, are LocalRAG's servers in it and up to date
  py app\\clients.py json                   the server list (for Cherry Studio: Settings → MCP → Add → Import from JSON)
  py app\\clients.py write jan|claude       puts the servers into the app's settings (the app must be closed;
                                           its file is kept next to it as *.before_localrag_<date>.json)

The servers are only "this folder's Python + a script": no keys, no settings, no versions inside the chat app.
Everything else comes from ⚙ Settings when the server starts – change it there, restart the server in the app.
Other servers in the app are left as they are.
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools → environment

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    with contextlib.suppress(Exception):
        _s.reconfigure(encoding="utf-8", errors="replace")

APP = config.APP
WIN = sys.platform == "win32"
NAMES = {"books": "books", "knowledge": "knowledge", "local-rag": "local-rag", "filesystem": "filesystem"}
DESCR = {"books": "convert books, find_page", "knowledge": "encyclopedia", "local-rag": "search the books",
         "filesystem": "read the converted books"}


def appdata() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")


CLIENTS = {
    "jan": {"name": "Jan", "file": lambda: appdata() / "Jan" / "data" / "mcp_config.json", "exe": "Jan.exe", "write": True},
    "claude": {"name": "Claude Desktop", "file": lambda: appdata() / "Claude" / "claude_desktop_config.json", "exe": "claude.exe",
               "write": True},
    "cherry": {"name": "Cherry Studio", "file": lambda: appdata() / "CherryStudio", "exe": "Cherry Studio.exe", "write": False},
}


def servers() -> dict:
    """LocalRAG's four MCP servers for THIS folder."""
    py = config.python_exe()
    if py.lower().endswith("pythonw.exe"):
        py = py[:-5] + ".exe"
    env = {"PYTHONIOENCODING": "utf-8"}
    return {
        "books": {"command": py, "args": [str(APP / "books_mcp_server.py")], "env": dict(env)},
        "knowledge": {"command": py, "args": [str(APP / "knowledge_mcp_server.py")], "env": dict(env)},
        "local-rag": {"command": py, "args": [str(APP / "mcp_launch.py"), "local-rag"], "env": dict(env)},
        "filesystem": {"command": py, "args": [str(APP / "mcp_launch.py"), "filesystem"], "env": dict(env)},
    }


def role(srv: dict) -> str:
    a = " ".join(str(x) for x in [srv.get("command", "")] + list(srv.get("args") or []))
    if "books_mcp_server.py" in a:
        return "books"
    if "knowledge_mcp_server.py" in a:
        return "knowledge"
    if "mcp-local-rag" in a or re.search(r"mcp_launch\.py\S*\s+local-rag", a):
        return "local-rag"
    if re.search(r"mcp_launch\.py\S*\s+filesystem", a) or ("server-filesystem" in a and re.search(r"[\\/](Documents|Dokumenti)\b", a)):
        return "filesystem"
    return ""


def merge(current: dict | None, client: str = "jan") -> tuple[dict, list]:
    """The app's settings with LocalRAG's servers replaced/added; everything else unchanged."""
    cfg = json.loads(json.dumps(current or {}))
    srvs = cfg.setdefault("mcpServers", {})
    notes = []
    names = {}
    for n, s in list(srvs.items()):
        r = role(s)
        if r and r not in names:
            names[r] = n
        elif r:                                       # a second entry for the same server: drop the duplicate
            srvs.pop(n)
            notes.append(f"removed duplicate '{n}'")
    for r, s in servers().items():
        n = names.get(r, NAMES[r])
        old = srvs.get(n) or {}
        new = dict(s)
        if client == "jan":
            new.update({"type": "stdio", "active": old.get("active", True)})
        # keep keys a user added to the env (e.g. extra variables) – but never LocalRAG settings: they live in ⚙ Settings
        extra = {k: v for k, v in (old.get("env") or {}).items()
                 if k not in config.BY_KEY and not k.startswith(("JAN_", "LLM_", "RAG_")) and k not in
                 ("BASE_DIR", "DB_PATH", "CACHE_DIR", "MODEL_NAME", "PYTHONIOENCODING")}
        new["env"] = {**new["env"], **extra}
        if old != new:
            notes.append(f"'{n}' ({DESCR[r]}): " + ("updated" if old else "added"))
        srvs[n] = new
    return cfg, notes


def adopt(current: dict | None) -> list:
    """Settings that used to be typed into the chat app (keyword weight, LLM address …) move into ⚙ Settings once,
    so nothing is lost when the app's entries become plain 'python + script'."""
    d = config.load()
    took = []
    for s in ((current or {}).get("mcpServers") or {}).values():
        if not role(s):
            continue
        env = s.get("env") or {}
        for k, v in env.items():
            if k in config.BY_KEY and config.BY_KEY[k].type not in ("path", "file") and str(v).strip() \
                    and k not in d["values"] and not config.validate(k, str(v)) and str(v) != config.BY_KEY[k].default:
                d["values"][k] = str(v).strip()
                took.append(f"{k}={v}")
        url = env.get("JAN_API_URL") or env.get("LLM_API_URL")
        if url and not d["llm"].get("profiles"):
            d["llm"]["profiles"] = [{"id": "imported", "name": "LLM server (from the chat app)", "kind": "openai",
                                     "url": re.sub(r"/chat/completions/?$", "", url.strip()),
                                     "model": env.get("JAN_MODEL", ""), "no_think": True}]
            d["llm"]["active"] = "imported"
            took.append(f"LLM server {url}")
    if took:
        config.save(d)
        config.apply()
    return took


def is_running(exe: str) -> bool:
    if not WIN:
        return False
    try:
        o = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/NH"], capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return exe.lower() in o.lower()
    except Exception:
        return False


def status() -> list:
    out = []
    want = servers()
    for cid, c in CLIENTS.items():
        f = c["file"]()
        st = {"id": cid, "name": c["name"], "installed": f.exists() or (f.parent.exists() and cid != "cherry"),
              "file": str(f), "writable": c["write"], "running": is_running(c["exe"])}
        if c["write"] and f.is_file():
            try:
                cur = json.loads(f.read_text(encoding="utf-8")).get("mcpServers", {})
                have = {role(s): s for s in cur.values() if role(s)}
                st["servers"] = {r: ("ok" if r in have and have[r].get("command") == want[r]["command"]
                                     and list(have[r].get("args") or []) == want[r]["args"] else
                                     ("old" if r in have else "missing")) for r in want}
                st["ok"] = all(v == "ok" for v in st["servers"].values())
            except Exception as e:
                st["error"] = f"cannot read: {e}"
                st["ok"] = False
        else:
            st["ok"] = None if not c["write"] else False
        out.append(st)
    return out


def write(cid: str) -> int:
    c = CLIENTS.get(cid)
    if not c or not c["write"]:
        print(f"'{cid}' cannot be written automatically – use: clients.py json")
        return 2
    f = c["file"]()
    if is_running(c["exe"]):
        print(f"❌ {c['name']} is running – close it first (it would overwrite the file when it quits).")
        return 1
    cur = {}
    if f.exists():
        try:
            cur = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"❌ {f} is not valid JSON ({e}) – fix or remove it first.")
            return 1
    elif not f.parent.exists():
        print(f"❌ {c['name']} not found ({f.parent}) – install it and start it once.")
        return 1
    took = adopt(cur)
    cfg, notes = merge(cur, cid)
    if took:
        notes.append("moved into ⚙ Settings: " + ", ".join(took))
    if f.exists():
        bk = f.with_name(f"{f.stem}.before_localrag_{datetime.now():%Y%m%d_%H%M%S}.json")
        shutil.copy2(f, bk)
        print(f"   previous settings kept: {bk.name}")
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(f)
    for n in notes or ["nothing to change – already up to date"]:
        print(f"   • {n}")
    print(f"✅ {c['name']}: {f}\n   Start {c['name']} – the LocalRAG servers should be green.")
    return 0


def main() -> int:
    a = sys.argv[1:]
    if not a or a[0] == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=1))
        return 0
    if a[0] == "json":
        print(json.dumps({"mcpServers": servers()}, ensure_ascii=False, indent=2))
        return 0
    if a[0] == "write" and len(a) > 1:
        return write(a[1])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
