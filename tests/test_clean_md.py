import clean_md as c


def test_listing_numbers_are_removed():
    lines, n = c.strip_listing_numbers(["1 def f():", "2     return 1", "3 print(f())"])
    assert lines == ["def f():", "    return 1", "print(f())"]
    assert n == 3


def test_code_between_prose_is_fenced():
    out = c.fence_code(["Some text here that is prose.", "def f(x):", "    return x * 2", "print(f(3))", "",
                        "More prose follows here."])
    assert out[1] == "```python" and out[5] == "```"
    assert out[0].startswith("Some text") and out[-1].startswith("More prose")


def test_clean_markdown_marks_version_and_fences_code():
    text = "Chapter 1\n\nThis is a para-\ngraph.\n\ndef f(x):\n    return x\n"
    out, stats = c.clean_markdown(text)
    assert out.startswith(f"<!-- cleaned: {c.VERSION} -->")
    assert c.is_cleaned(out[:200])
    assert "paragraph." in out                     # hyphenated line break joined
    assert "```python\ndef f(x):\n    return x\n```" in out
    assert stats["new_code_blocks"] == 1


def test_clean_markdown_is_idempotent():
    once, _ = c.clean_markdown("Intro text.\n\ndef g():\n    return 2\n")
    twice, _ = c.clean_markdown(once)
    assert twice.count("```python") == once.count("```python") == 1


def test_same_tokens_ignores_whitespace_only():
    assert c._same_tokens("def f(x):\n return x", "def f( x ):\n    return x")
    assert not c._same_tokens("return x", "return y")


def test_parse_error_reports_syntax_error():
    assert c.parse_error("x = 1\n") == ""
    assert c.parse_error("def f(:\n  pass").startswith("SyntaxError")


def test_pep8_formats_code():
    assert c.pep8("x=1\ny =[1,2]\n") == "x = 1\ny = [1, 2]"


def test_typographic_hyphen_line_breaks_are_joined_but_compounds_kept():
    text = ("Some claim it is per‐ sonal and ephem‐\neral. Use the command‐line tool, a built‐in one.\n"
            "Later the command‐ line again and built‐\nin again.\n")
    out, n = c.fix_hyphens(text)
    assert "personal" in out and "ephemeral" in out
    assert out.count("command-line") == 2 and out.count("built-in") == 2
    assert "‐" not in out and n == 2


def test_ascii_hyphen_at_line_end_keeps_real_compounds():
    out, _ = c.clean_markdown("We use a built-in parser here. Every\nbuilt-\nin parser is fast, and the ex-\necutes part runs.\n")
    assert "built-in parser is fast" in out and "executes" in out


def test_already_cleaned_book_gets_only_the_hyphen_patch(tmp_path, monkeypatch):
    import json
    import books_mcp_server as b
    docs, db = tmp_path / "Documents", tmp_path / "RAG_DB"
    (docs / "archi").mkdir(parents=True)
    db.mkdir()
    f = docs / "archi" / "SRE.md"
    f.write_text(f"<!-- cleaned: {c.VERSION} -->\n# Foreword\n\nIt is per‐ sonal, a built‐in tool.\n", encoding="utf-8")
    (db / "_progress.json").write_text(json.dumps({"archi/SRE.md": 12, "archi/Other.md": 3}))
    monkeypatch.setattr(b, "OUTPUT_DIR", docs)
    monkeypatch.setattr(b, "RAG_DB_PATH", db)
    assert b.clean_file(f) == "text fixes: hyphenated words joined 1"
    assert "It is personal, a built-in tool." in f.read_text(encoding="utf-8")
    assert json.loads((db / "_progress.json").read_text()) == {"archi/Other.md": 3}     # re-ingested next build


def test_light_fixes_on_already_cleaned_text():
    text = ("S U M M A R Y\n\nThis summary is about the confer- ence and its pre- and post-processing. Use the\n"
            "soft­hyphen and zero​width chars. A conference talk. Icon  here. "
            "It doesnâ\u0080\u0099t work.\n\n```python\nx = a- b\n```\n")
    out, st = c.light_fixes(text)
    assert out.startswith("SUMMARY")
    assert "the conference and its pre- and post-processing" in out
    assert "softhyphen" in out and "zerowidth" in out and "" not in out
    assert "x = a- b" in out                                   # code untouched
    assert st["broken_words_joined"] == 2 and st["invisible_chars_removed"] == 2 and st["symbol_font_chars_fixed"] == 1


def test_mojibake_is_repaired_when_ftfy_is_installed():
    pytest = __import__("pytest")
    pytest.importorskip("ftfy")
    out, st = c.light_fixes("It doesnâ\u0080\u0099t matter, cafÃ© is open.\n")
    assert "doesn’t" in out and "café" in out and st["mojibake_paragraphs_fixed"] == 1


def test_text_check_finds_and_counts_problems(tmp_path):
    import text_check as t
    txt = ("Google is big. It is per‐ sonal and personal. The confer- ence, a conference.\n\n"
           + "Running Header\n" * 21 + "end.Next sentence here, a summary. S U M M A R Y �\n")
    r = t.check_text(txt)
    for k in ("broken_hyphen", "repeated_line", "no_space", "letter_spaced", "replacement"):
        assert r["counts"][k] >= 1, k
    assert r["counts"]["broken_hyphen"] == 2 and r["score"] > 10


def test_symbol_font_greek_and_math_are_mapped_back_and_dot_leaders_fixed():
    out, st = c.light_fixes("learning rate , sum  x   and f/x\n\nPreface����� 7\n")
    assert "learning rate η, sum ∑ x ≤ ∞ and ∂f/∂x" in out
    assert "Preface … 7" in out and st["dot_leaders_fixed"] == 1


def test_text_check_ignores_other_scripts_and_formula_letters():
    import text_check as t
    r = t.check_text("Это книга о Docker и контейнерах. Variables a b c d and x y z w are fine.\n" * 5)
    assert r["counts"].get("garbage", 0) == 0 and r["counts"].get("letter_spaced", 0) == 0


def test_clean_existing_skips_generated_folders(tmp_path, monkeypatch):
    import books_mcp_server as b
    docs = tmp_path / "Documents"
    for d in ("Forex", "_Destileria/Forex/pages", "_Knowledge/Forex"):
        (docs / d).mkdir(parents=True)
    (docs / "Forex" / "book.md").write_text("Some text per‐ sonal here, personal.\n", encoding="utf-8")
    (docs / "_Destileria" / "Forex" / "pages" / "001_x.md").write_text("generated per‐ sonal\n", encoding="utf-8")
    (docs / "_Knowledge" / "Forex" / "t.md").write_text("generated per‐ sonal\n", encoding="utf-8")
    monkeypatch.setattr(b, "OUTPUT_DIR", docs)
    monkeypatch.setattr(b, "ARCHIVE", tmp_path / "orig.zip")
    out = b.clean_existing(use_llm=False, echo=lambda m: None)
    assert "Cleaned: 1" in out or "1/1" in out or "Cleaned" in out
    assert "‐" in (docs / "_Destileria" / "Forex" / "pages" / "001_x.md").read_text(encoding="utf-8")
    assert "‐" in (docs / "_Knowledge" / "Forex" / "t.md").read_text(encoding="utf-8")
