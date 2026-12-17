#!/usr/bin/env python3
"""
mcp_launch.py – starts a Node MCP server with LocalRAG's settings, for chat apps (Jan, Claude Desktop, Cherry Studio).

  python app\\mcp_launch.py local-rag      the RAG search (mcp-local-rag) on MCP\\RAG_DB
  python app\\mcp_launch.py filesystem     read access to the converted books (MCP\\Documents)

The chat app only knows "python + this file"; every setting (folders, search model, keyword weight, reranker,
Node.js in MCP\\runtime) comes from ⚙ Settings at start. So a change in the panel needs only a restart of the
server in the chat app – never new chat-app settings.
"""
from __future__ import annotations

import config  # noqa: F401  – settings.json + bundled tools → environment

import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path

RAG_PACKAGE = "mcp-local-rag@0.23.5"
FS_PACKAGE = "@modelcontextprotocol/server-filesystem"


def rag_env() -> dict:
    env = dict(os.environ)
    db = Path(env.get("RAG_DB_PATH", config.ROOT / "RAG_DB"))
    with contextlib.suppress(Exception):             # the database decides model and precision – never mix them
        m = json.loads((db / "_model.json").read_text(encoding="utf-8"))
        if m.get("MODEL_NAME"):
            env["MODEL_NAME"] = m["MODEL_NAME"]
        if m.get("RAG_DTYPE"):
            env["RAG_DTYPE"] = m["RAG_DTYPE"]
    env["DB_PATH"], env["BASE_DIR"] = str(db), env.get("OUTPUT_DIR", str(config.ROOT / "Documents"))
    env["CACHE_DIR"] = env.get("RAG_CACHE_DIR", str(config.ROOT / "Models"))
    if env.get("RERANK_ENGINE", "auto") != "off":
        py = env.get("LOCALRAG_PYTHON", sys.executable)
        env["RAG_RERANK_CMD"] = f'"{py}" "{config.APP / "rerank.py"}" --query {{query}} --top {{top}}'
    else:
        env.pop("RAG_RERANK_CMD", None)
    for k in [k for k, v in env.items() if v == ""]:  # mcp-local-rag warns about empty values
        env.pop(k)
    return env


def command(name: str) -> tuple[list, dict]:
    npx = config.npx_cmd()
    if name == "local-rag":
        return [npx, "-y", RAG_PACKAGE], rag_env()
    if name == "filesystem":
        return [npx, "-y", FS_PACKAGE, os.environ.get("OUTPUT_DIR", str(config.ROOT / "Documents"))], dict(os.environ)
    raise SystemExit(f"unknown server: {name} (local-rag | filesystem)")


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, env = command(sys.argv[1])
    try:
        return subprocess.call(cmd, env=env)         # stdin/stdout pass straight through (MCP over stdio)
    except FileNotFoundError:
        print(f"Node.js not found ({cmd[0]}) – LocalRAG panel → ⚙ Settings → Components → Node.js", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
