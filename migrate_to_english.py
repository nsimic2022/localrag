#!/usr/bin/env python3
"""
migrate_to_english.py – one-time renaming of the MCP folder from Serbian to English names.

Renames folders and data files and converts their contents (markers in .md, keys in JSON files),
so that everything keeps working with the English scripts. Nothing is deleted except the old Serbian
script files that the English ones replace. Safe to run more than once.

  py migrate_to_english.py            # do it
  py migrate_to_english.py --dry-run  # only show what would change

The conversion functions are also used by the scripts themselves, so an old file that is found
later (e.g. restored from a backup) is converted automatically when it is read.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

MCP = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
#  key / value translations (used by the scripts too)
# ---------------------------------------------------------------------------
MAP_KEYS = {"sekcije": "sections", "teme": "topics", "naziv": "name", "opis": "description", "upiti": "queries",
            "redni": "order", "knjige": "books", "napravljeno": "created", "izvor": "source", "oblast": "domain"}
STATE_KEYS = {"fajl": "file", "datum": "date", "sekundi": "seconds", "poslednja_greska": "last_error", "kod": "code",
              "greska": "error", "knjiga": "book", "odlomaka": "passages", "duplikata": "duplicates", "pogodaka": "hits",
              "jedinstvenih": "unique", "znakova": "chars"}
STATUS_VALUES = {"greska": "error", "osvezi": "refresh"}
PLAN_KEYS = {"iskljuci": "drop", "zadrzi": "keep", "slicnost": "similarity", "vrsta": "kind", "odobreno": "approved"}
KIND_VALUES = {"duplikat": "duplicate", "drugo izdanje / delimično isto": "other edition / partly the same", "ručno": "manual",
               "ispravljeno ručno": "manual", "starije izdanje": "older edition",
               "ručno (ista knjiga / starije izdanje)": "manual (same book / older edition)",
               "pokvaren": "broken", "fragment": "fragment"}
REJECT_KEYS = {"knjiga": "book", "red": "line", "vrsta": "kind", "razlog": "reason", "greska": "error", "kod": "code",
               "pokusaj1": "attempt1", "razlog1": "reason1", "pokusaj2_nivoi": "attempt2_levels", "pokusaj2_kod": "attempt2_code",
               "razlog2": "reason2", "datum": "date"}
HISTORY_KEYS = {"akcija": "action", "naziv": "name", "komanda": "command", "faze": "stages", "pocetak": "start", "kraj": "end",
                "izlaz": "exit_code", "trajanje_s": "duration_s", "ishod": "result", "zaustavljeno": "stopped"}
RESULT_VALUES = {"greška": "failed", "zaustavljeno": "stopped"}
SETTINGS_KEYS = {"ZNANJE_KOD_DOCKER": "KNOWLEDGE_CODE_DOCKER"}
CODE_SUMMARY = [(" ne radi", " fail"), (" nije pokretano", " not run"), (" ispravljeno", " fixed"), (" radi", " run")]
REASONS = {"mreža / fajlovi / GUI / input – ne pokreće se automatski": "network / files / GUI / input – not run automatically",
           "server / GUI / input – ne završava se sam": "server / GUI / input – does not finish by itself",
           "traži internet (kontejner je bez mreže)": "needs the internet (the container has no network)",
           "traži ulazni fajl koji nije uz primer": "needs an input file that is not part of the example",
           "REPL sesija": "REPL session", "nema paketa": "missing package"}


def _rk(d: dict, keys: dict) -> dict:
    return {keys.get(k, k): v for k, v in d.items()}


def convert_map(d: dict) -> dict:
    if "sekcije" not in d and "oblast" not in d:
        return d
    d = _rk(d, MAP_KEYS)
    d["sections"] = [dict(_rk(s, MAP_KEYS), topics=[_rk(t, MAP_KEYS) for t in s.get("teme", s.get("topics", []))])
                     for s in d.get("sections", [])]
    for s in d["sections"]:
        s.pop("teme", None)
    return d


def _code_summary(s: str) -> str:
    for a, b in CODE_SUMMARY:
        s = s.replace(a, b)
    return s


def convert_state(st: dict) -> dict:
    out = {}
    for tid, info in st.items():
        if isinstance(info, dict):
            info = _rk(info, STATE_KEYS)
            if info.get("status") in STATUS_VALUES:
                info["status"] = STATUS_VALUES[info["status"]]
            if isinstance(info.get("code"), str):
                info["code"] = _code_summary(info["code"])
            if isinstance(info.get("rag"), str):
                info["rag"] = info["rag"].replace("chunkova", "chunks")
        out[tid] = info
    return out


def convert_plan(items: list) -> list:
    out = []
    for it in items:
        it = _rk(it, PLAN_KEYS)
        if it.get("kind") in KIND_VALUES:
            it["kind"] = KIND_VALUES[it["kind"]]
        for k in ("drop", "keep"):
            if isinstance(it.get(k), str):
                it[k] = it[k].replace("/Dokumenti/", "/Documents/")
        out.append(it)
    return out


def convert_check(items: list) -> list:
    return [_rk(c, {"slicnost": "similarity"}) for c in items]


def convert_reject(r: dict) -> dict:
    r = _rk(r, REJECT_KEYS)
    if r.get("kind") in KIND_VALUES:
        r["kind"] = KIND_VALUES[r["kind"]]
    return r


ACTION_IDS = {"sredi": "clean", "premesti": "move_done", "odbijeni": "rejected", "z_status": "k_status", "z_nove_dodaj": "k_new_apply",
              "z_nove": "k_new", "z_sve": "k_all", "z_tema": "k_topic", "z_kod": "k_test_code", "z_mapa": "k_map",
              "nb_proba": "db_speed_test", "nb_build": "db_build", "chk_knjige": "chk_books", "chk_znanje": "chk_knowledge"}


def convert_history(r: dict) -> dict:
    r = _rk(r, HISTORY_KEYS)
    if r.get("action") in ACTION_IDS:
        r["action"] = ACTION_IDS[r["action"]]
    if r.get("result") in RESULT_VALUES:
        r["result"] = RESULT_VALUES[r["result"]]
    return r


def convert_md(text: str) -> str:
    """Markers inside .md files (books and knowledge pages)."""
    if "<!--" not in text and not text.startswith("---"):
        return text
    t = text
    t = re.sub(r"<!-- sredjeno: (v\d+) bez-llm -->", r"<!-- cleaned: \1 no-llm -->", t)
    t = re.sub(r"<!-- sredjeno: (v\d+) -->", r"<!-- cleaned: \1 -->", t)
    t = re.sub(r"<!-- strana (\d+) -->", r"<!-- page \1 -->", t)
    t = t.replace("<!-- kod-nepopravljen: ", "<!-- code-not-fixed: ")
    t = re.sub(r"<!-- kod-ispravljen \(OCR\): (.*?)-->", lambda m: "<!-- code-fixed (OCR): " + m.group(1).replace("dodato ", "added ") + "-->", t)
    t = t.replace("![strana ", "![page ")

    def code_mark(m):
        s = m.group(1)
        s = s.replace("ok – pokrenut posle ispravke", "ok – ran after a fix").replace("ok – pokrenut", "ok – ran")
        s = s.replace("GREŠKA: ", "ERROR: ").replace("nije pokretan (", "not run (")
        for a, b in REASONS.items():
            s = s.replace(a, b)
        return "<!-- code: " + s + " -->"
    t = re.sub(r"<!-- kod: (.*?) -->", code_mark, t)
    if t.startswith("---\n"):                                # knowledge page front matter
        head, sep, rest = t[4:].partition("\n---\n")
        if sep:
            fm = {"tema:": "topic:", "oblast:": "domain:", "datum:": "date:", "izvora_knjiga:": "source_books:",
                  "odlomaka:": "passages:", "izbaceno_duplikata:": "duplicates_removed:", "kod_provera:": "code_check:"}
            lines = []
            for ln in head.split("\n"):
                for a, b in fm.items():
                    if ln.startswith(a):
                        ln = b + ln[len(a):]
                        if b == "code_check:":
                            ln = _code_summary(ln)
                lines.append(ln)
            t = "---\n" + "\n".join(lines) + "\n---\n" + rest
    return t


# ---------------------------------------------------------------------------
#  one-time migration of the folder
# ---------------------------------------------------------------------------
FOLDERS = [("Ulaz_Knjige", "Input_Books"), ("Dokumenti", "Documents"), ("Ulaz_Gotovo", "Input_Done"), ("Modeli", "Models"),
           ("RAG_Baza", "RAG_DB"), ("_izvestaji", "_reports"), ("_duplikati", "_duplicates"), ("docker_kod", "docker_code"),
           ("Documents/_Znanje", "Documents/_Knowledge"), ("_reports/panel/logovi", "_reports/panel/logs"),
           ("_reports/rag_test", "_reports/embedding_test")]
FILES = [("Documents/_konverzija.log", "Documents/_conversion.log"), ("Input_Done/_premesteno.txt", "Input_Done/_moved.txt"),
         ("_reports/odbijen_kod.jsonl", "_reports/rejected_code.jsonl"), ("_reports/odbijen_kod_pregled.md", "_reports/rejected_code_report.md"),
         ("_reports/duplikati_plan.json", "_reports/duplicates_plan.json"), ("_reports/duplikati_proveri.json", "_reports/duplicates_check.json"),
         ("_reports/duplikati_pregled.txt", "_reports/duplicates_report.txt"), ("_reports/provera_duplikata_13dec.txt", "_reports/duplicates_check_13dec.txt"),
         ("_reports/merenje_embedding.md", "_reports/embedding_benchmark.md"), ("_reports/panel/istorija.jsonl", "_reports/panel/history.jsonl"),
         ("panel_podesavanja.json", "panel_settings.json"), ("Documents/_Knowledge/_znanje.log", "Documents/_Knowledge/_knowledge.log")]
OLD_SCRIPTS = ["knjige_mcp_server.py", "sredi_md.py", "znanje_mcp_server.py", "merenje_embedding.py", "nova_baza.py",
               "Pokreni_Panel.bat", "instaliraj.ps1", "UPUTSTVO.md"]


def _say(*a):
    print(*a, flush=True)


def _rename(a: Path, b: Path, dry: bool):
    if a.exists() and not b.exists():
        _say(f"  rename  {a.relative_to(MCP)}  ->  {b.relative_to(MCP)}")
        if not dry:
            b.parent.mkdir(parents=True, exist_ok=True)
            a.rename(b)
    elif a.exists() and b.exists():
        _say(f"  ⚠ both exist, left as is: {a.relative_to(MCP)} / {b.relative_to(MCP)}")


def _json_file(p: Path, fn, dry: bool, jsonl: bool = False):
    if not p.exists():
        return
    txt = p.read_text(encoding="utf-8")
    if jsonl:
        rows = []
        for l in txt.splitlines():
            if not l.strip():
                continue
            try:
                rows.append(json.dumps(fn(json.loads(l)), ensure_ascii=False))
            except ValueError:                       # damaged line (e.g. written while the disk was full) – keep as is
                rows.append(l)
        new = "\n".join(rows) + ("\n" if rows else "")
    else:
        try:
            new = json.dumps(fn(json.loads(txt)), ensure_ascii=False, indent=1)
        except ValueError:
            _say(f"  ⚠ not valid JSON, left as is: {p.relative_to(MCP)}")
            return
    if new != txt:
        _say(f"  convert {p.relative_to(MCP)}")
        if not dry:
            p.write_text(new, encoding="utf-8")


def migrate(dry: bool = False):
    _say(f"MCP folder: {MCP}" + ("   (dry run – nothing is changed)" if dry else ""))
    _say("1) folders and files")
    for a, b in FOLDERS:
        _rename(MCP / a, MCP / b, dry)
    for a, b in FILES:
        _rename(MCP / a, MCP / b, dry)
    docs = MCP / ("Documents" if (MCP / "Documents").exists() or not dry else "Dokumenti")
    kn = docs / ("_Knowledge" if (docs / "_Knowledge").exists() or not dry else "_Znanje")
    for dom in (sorted(p for p in kn.iterdir() if p.is_dir()) if kn.exists() else []):
        _rename(dom / "_mapa_tema.json", dom / "_topic_map.json", dry)
        _rename(dom / "_mapa_tema_qwen.json", dom / "_topic_map_qwen.json", dry)
        _rename(dom / "_stanje.json", dom / "_state.json", dry)
        if (dom / "000_Indeks.md").exists():
            _rename(dom / "000_Indeks.md", dom / "000_Index.md", dry)
    for d in (sorted(docs.rglob("*_slike")) if docs.exists() else []):
        if d.is_dir():
            _rename(d, d.with_name(d.name[:-6] + "_images"), dry)
    _say("2) contents of data files")
    for dom in (sorted(p for p in kn.iterdir() if p.is_dir()) if kn.exists() else []):
        for name in ("_topic_map.json", "_topic_map_qwen.json"):
            _json_file(dom / name, convert_map, dry)
        _json_file(dom / "_state.json", convert_state, dry)
    rep = MCP / "_reports"
    _json_file(rep / "duplicates_plan.json", convert_plan, dry)
    _json_file(rep / "duplicates_check.json", convert_check, dry)
    _json_file(rep / "rejected_code.jsonl", convert_reject, dry, jsonl=True)
    _json_file(rep / "panel" / "history.jsonl", convert_history, dry, jsonl=True)
    _json_file(MCP / "panel_settings.json", lambda d: {SETTINGS_KEYS.get(k, k): v for k, v in d.items()}, dry)
    _say("3) markers in .md files (books and encyclopedia pages)")
    n = 0
    for p in (docs.rglob("*.md") if docs.exists() else []):
        try:
            t = p.read_text(encoding="utf-8")
        except Exception:
            continue
        new = convert_md(t)
        if new != t:
            n += 1
            if not dry:
                p.write_text(new, encoding="utf-8")
        if "_slike/" in new and not dry:                     # image links of renamed image folders
            p.write_text(new.replace("_slike/", "_images/"), encoding="utf-8")
    _say(f"  {n} .md files converted")
    _say("4) old Serbian script files (replaced by the English ones)")
    old_docker = MCP / "docker_kod" / "Dockerfile"
    if old_docker.exists() and (MCP / "docker_code" / "Dockerfile").exists():
        _say("  remove  docker_kod (replaced by docker_code)")
        if not dry:
            try:
                old_docker.unlink()
                (MCP / "docker_kod").rmdir()
            except OSError as e:
                _say(f"    ⚠ could not remove ({e}) – delete it by hand")
    for s in OLD_SCRIPTS:
        p = MCP / s
        if p.exists():
            _say(f"  remove  {s}")
            if not dry:
                try:
                    p.unlink()
                except OSError as e:
                    _say(f"    ⚠ could not remove ({e}) – delete it by hand")
    _say("✅ done" if not dry else "(dry run finished)")


if __name__ == "__main__":
    migrate("--dry-run" in sys.argv)
