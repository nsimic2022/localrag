import destileria as d


def _text(prefix, n=80):
    return " ".join(f"{prefix}{i} alpha beta gamma" for i in range(n))


def test_dup_index_finds_near_duplicate_and_ignores_other_text():
    ix = d.DupIndex()
    ix.add("c1", d.sketch(_text("word")))
    assert ix.dup_of(d.sketch(_text("word") + " a short extra tail")) == "c1"
    assert ix.dup_of(d.sketch(_text("other"))) is None


def test_dup_index_ignores_tiny_chunks():
    ix = d.DupIndex()
    ix.add("c1", d.sketch("tiny"))
    assert ix.dup_of(d.sketch("tiny")) is None


def test_norm_key_and_slug():
    assert d.norm_key("  Git  Rebase -i ") == "git rebase -i"
    assert d._slug("Git rebase: interactive!") == "git-rebase-interactive"


def test_placeholders_get_runnable_values():
    code, missing = d._fill_placeholders("git push <remote> <branch>")
    assert code == "git push origin feature" and missing == []


def test_help_options_parsed():
    opts = d._help_options("Usage: ls [OPTION]...\n  -a, --all   do not ignore\n  -l   long\n      --color[=WHEN]  colorize")
    assert {"-a", "-l", "--color"} <= set(opts)


def test_every_role_has_rules():
    for role in ("EXTRACTOR", "MERGER", "REVIEWER", "TESTER", "AUDITOR"):
        assert d.rules(role).strip(), role
