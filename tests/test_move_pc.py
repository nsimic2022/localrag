import json
import shutil
import subprocess
from pathlib import Path

import pytest

import move_pc


def test_guess_old_root_windows_paths(tmp_path):
    paths = [r"C:\Users\nsimic\Downloads\MCP\Documents\Python\a.md",
             r"C:\Users\nsimic\Downloads\MCP\Documents\Trading\b.md",
             r"D:\x\Dokumenti\c.md"]
    assert move_pc.guess_old_root(paths, tmp_path) == r"C:\Users\nsimic\Downloads\MCP"


def test_guess_old_root_none_when_inside(tmp_path):
    p = str(tmp_path / "Documents" / "a.md")
    assert move_pc.guess_old_root([p], tmp_path) is None


def test_fix_json_rewrites_all_spellings(tmp_path, monkeypatch):
    monkeypatch.setattr(move_pc, "ROOT", tmp_path)
    f = tmp_path / "Documents" / "_Destileria" / "Forex" / "state.json"
    f.parent.mkdir(parents=True)
    old = r"C:\Users\old\MCP"
    data = {"a": old + r"\Documents\x.md", "b": "c:/users/old/mcp/Documents/y.md", "keep": r"C:\Other\z.md"}
    f.write_text(json.dumps(data), encoding="utf-8")
    new = r"E:\LocalRAG"
    assert move_pc.fix_json(old, new, tmp_path / "bk", dry=True) == 1
    assert json.loads(f.read_text(encoding="utf-8")) == data                       # dry run changes nothing
    assert move_pc.fix_json(old, new, tmp_path / "bk", dry=False) == 1
    got = json.loads(f.read_text(encoding="utf-8"))
    assert got["a"] == r"E:\LocalRAG\Documents\x.md"
    assert got["b"] == "E:/LocalRAG/Documents/y.md"
    assert got["keep"] == r"C:\Other\z.md"
    assert (tmp_path / "bk" / "Documents" / "_Destileria" / "Forex" / "state.json").exists()   # backup


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_relocate_map_paths():
    mjs = Path(move_pc.RELOCATE).as_uri()
    code = (f"import {{ mapPaths }} from '{mjs}';"
            "console.log(JSON.stringify(mapPaths(['C:\\\\A\\\\MCP\\\\Documents\\\\x y.md', 'D:\\\\B\\\\z.md'],"
            " 'c:/a/mcp/', 'E:\\\\New')))")
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True)
    if "lancedb" in r.stderr:
        pytest.skip("module import needs no lancedb, but node resolved it")
    assert json.loads(r.stdout) == [["C:\\A\\MCP\\Documents\\x y.md", "E:\\New\\Documents\\x y.md"]]
