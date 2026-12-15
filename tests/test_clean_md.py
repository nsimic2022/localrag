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
