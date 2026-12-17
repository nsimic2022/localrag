"""
settings_api.py – what the panel's ⚙ Settings page calls: read/save every setting, LLM profiles (with their keys),
list the models of a server, test the connection. Keys go to MCP\\secrets.dat only and never back to the browser.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
import uuid

import config


def describe() -> dict:
    return config.describe()


def _clean_profile(p: dict) -> dict:
    kind = p.get("kind") if p.get("kind") in config.LLM_KINDS else "openai"
    url = str(p.get("url", "")).strip().rstrip("/")
    url = re.sub(r"/chat/completions$", "", url)
    if url and not re.match(r"^https?://[^\s/]+", url):
        raise ValueError(f"LLM '{p.get('name') or '?'}': the address must start with http:// or https://")
    name = str(p.get("name", "")).strip()[:80] or config.LLM_KINDS[kind][0]
    pid = re.sub(r"[^a-zA-Z0-9_-]", "", str(p.get("id") or "")) or uuid.uuid4().hex[:8]
    return {"id": pid, "name": name, "kind": kind, "url": url, "model": str(p.get("model", "")).strip()[:200],
            "no_think": p.get("no_think") is not False}


def save(data: dict) -> dict:
    """data = {values: {KEY: value}, llm: {active, profiles}, keys: {profile_id: "new key" | "" (remove)}}"""
    d = config.load()
    errors = []
    changed = []
    for k, v in (data.get("values") or {}).items():
        if k not in config.BY_KEY:
            continue
        v = "" if v is None else str(v).strip()
        err = config.validate(k, v)
        if err:
            errors.append(err)
            continue
        if d["values"].get(k, "") != v:
            changed.append(k)
            if v == "":
                d["values"].pop(k, None)
            else:
                d["values"][k] = v
    if "llm" in data:
        profs = [_clean_profile(p) for p in (data["llm"].get("profiles") or [])][:30]
        ids = [p["id"] for p in profs]
        if len(set(ids)) != len(ids):
            errors.append("Two LLM profiles have the same id")
        active = data["llm"].get("active") if data["llm"].get("active") in ids else (ids[0] if ids else "")
        if profs != d["llm"].get("profiles") or active != d["llm"].get("active"):
            changed.append("LLM")
        d["llm"] = {"active": active, "profiles": profs}
    if errors:
        raise ValueError("\n".join(errors))
    keys = data.get("keys") or {}
    if keys:
        sec = config.load_secrets()
        sec.pop("__unreadable__", None)
        valid = {p["id"] for p in d["llm"].get("profiles", [])}
        for pid, key in keys.items():
            if pid not in valid:
                continue
            key = str(key or "").strip()
            if key:
                if any(c in key for c in "\r\n "):
                    raise ValueError("The key must be one word without spaces")
                sec["llm:" + pid] = key
            else:
                sec.pop("llm:" + pid, None)
            changed.append("LLM key")
        for k in list(sec):                       # keys of deleted profiles go too
            if k.startswith("llm:") and k[4:] not in valid:
                sec.pop(k)
        config.save_secrets(sec)
    config.save(d)
    config.apply()
    restart = sorted({config.BY_KEY[k].restart for k in changed if k in config.BY_KEY and config.BY_KEY[k].restart}
                     | ({"chat"} if any(c.startswith("LLM") for c in changed) else set()))
    rebuild = [config.BY_KEY[k].label for k in changed if k in config.BY_KEY and config.BY_KEY[k].rebuild]
    return {"ok": True, "changed": changed, "restart": restart, "rebuild": rebuild}


# ---------------------------------------------------------------------------
#  LLM server checks
# ---------------------------------------------------------------------------
def _key_for(p: dict, key: str | None) -> str:
    if key:
        return key.strip()
    return config.load_secrets().get("llm:" + str(p.get("id", "")), "")


def _req(url: str, key: str, body: dict | None = None, timeout: float = 20):
    h = {"Content-Type": "application/json"}
    if key:
        h["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace") or "{}")


def _why(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        try:
            body = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            body = ""
        if e.code in (401, 403):
            return f"HTTP {e.code}: the server wants a (different) API key. {body}"
        if e.code == 404:
            return f"HTTP 404: wrong address – it should end with /v1 (e.g. http://host:8000/v1). {body}"
        return f"HTTP {e.code}: {body}"
    if isinstance(e, urllib.error.URLError):
        return f"Cannot reach the server: {e.reason} (address, VPN, firewall, is the server running?)"
    return f"{type(e).__name__}: {e}"


def llm_models(p: dict, key: str | None = None) -> dict:
    p = _clean_profile(p)
    if not p["url"]:
        return {"ok": False, "error": "Enter the server address first"}
    try:
        j = _req(p["url"] + "/models", _key_for(p, key), timeout=10)
        ids = [m.get("id") for m in j.get("data", []) if m.get("id")]
        return {"ok": True, "models": ids}
    except Exception as e:
        return {"ok": False, "error": _why(e)}


def llm_test(p: dict, key: str | None = None) -> dict:
    p = _clean_profile(p)
    if not p["url"]:
        return {"ok": False, "error": "Enter the server address first"}
    k = _key_for(p, key)
    model = p["model"]
    if not model:
        m = llm_models(p, key)
        if not m.get("ok") or not m.get("models"):
            return {"ok": False, "error": m.get("error") or "The server lists no models – enter the model name"}
        model = m["models"][0]
    body = {"model": model, "temperature": 0, "max_tokens": 8,
            "messages": [{"role": "user", "content": "Reply with the single word OK."}]}
    t0 = time.time()
    try:
        extra = {"chat_template_kwargs": {"enable_thinking": False}} if p["no_think"] else {}
        note = ""
        try:
            j = _req(config.chat_url(p["url"]), k, {**body, **extra}, 60)
        except urllib.error.HTTPError as e:
            if e.code != 400 or not extra:
                raise
            j = _req(config.chat_url(p["url"]), k, body, 60)      # servers that refuse unknown fields (OpenAI)
            note = "This server refuses the 'thinking off' field – untick 'Qwen: thinking off' for this profile."
        reply = (j.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        return {"ok": True, "model": model, "ms": int((time.time() - t0) * 1000), "note": note,
                "reply": re.sub(r"<think>.*?</think>", "", reply, flags=re.S).strip()[:80]}
    except Exception as e:
        return {"ok": False, "error": _why(e), "model": model}
