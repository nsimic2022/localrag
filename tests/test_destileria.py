import pytest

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


# ---------------------------------------------------------------- profiles
def test_profiles_exist_and_are_chosen_by_folder_name():
    assert d.list_profiles()[:6] == ["tech", "trading", "fitness", "philosophy", "psychology", "general"]
    cases = {"Forex": "trading", "Linux": "tech", "Python": "tech", "DevOps": "tech", "archi": "tech", "AI": "tech",
             "Win": "tech", "fitness": "fitness", "StrengthTraining": "fitness", "MachineLearning": "tech",
             "Stoicism": "philosophy", "CognitivePsychology": "psychology", "Cooking": "general"}
    for folder, prof in cases.items():
        assert d.match_profile(folder) == prof, folder


def test_profile_rules_are_added_to_general_rules():
    d.use_profile("trading")
    r = d.rules("EXTRACTOR")
    assert "careful person making notes" in r          # general role text
    assert "For an indicator" in r                     # trading role text
    assert "Never invent" in r and "Claims of profit" in r    # general + profile RULES
    sysp = d._extract_system("Forex")
    assert "indicator" in sysp and "calc: position size" in sysp
    d.use_profile("tech")
    assert "Split a command" in d.rules("EXTRACTOR")


def test_toposort_puts_prerequisites_first_and_survives_cycles():
    order = d._toposort(["c", "b", "a"], {"c": {"b"}, "b": {"a"}}, lambda n: n)
    assert order == ["a", "b", "c"]
    cyc = d._toposort(["x", "y"], {"x": {"y"}, "y": {"x"}}, lambda n: n)
    assert sorted(cyc) == ["x", "y"]


# ---------------------------------------------------------------- whole pipeline, fake LLM
BOOK1 = """# Pips

A pip is the smallest standard price move of a currency pair. For EUR/USD one pip is 0.0001. Traders measure
profit, loss and stop distance in pips, so every calculation in forex starts with the pip and its value in money.
Knowing the pip value lets you translate a chart distance into a risk in your account currency.

# Position size

Position size is calculated from the account risk and the stop distance in pips. Risk 1% of a 10,000 account with a
20 pip stop on EUR/USD: 100 / (20 x 10) = 0.5 lots. Always place the stop-loss first and then size the position, never
the other way round, because the stop is where the trade idea is wrong.
"""
BOOK2 = """# Risk rules

Never risk more than one or two percent of the account on a single trade. Place a stop-loss on every trade before
entering, and do not move it further away once the trade runs against you. Many beginners lose because they skip
the stop-loss or widen it, hoping the market comes back, and one bad trade wipes out a month of gains.
"""


def fake_llm(system, user, max_tokens=0):
    if system.startswith("ROLE: EXTRACTOR"):
        items = []
        if "pip is the smallest" in user:
            items.append({"key": "pip", "kind": "term", "topic": "Basics", "question": "What is a pip?",
                          "answer": "Smallest standard price move; EUR/USD 0.0001.", "example": None})
        if "Position size is calculated" in user:
            items.append({"key": "calc: position size", "kind": "calculation", "topic": "Risk",
                          "question": "How do you size a position?", "answer": "Risk money / (stop pips x pip value).",
                          "example": {"lang": "text", "code": "100 / (20 x 10) = 0.5 lots"}})
        if "stop-loss" in user:
            items.append({"key": "rule: always use a stop-loss", "kind": "rule", "topic": "Risk",
                          "question": "When do you place the stop-loss?", "answer": "On every trade, before entering.",
                          "example": None})
        return {"items": items, "confirms": [], "no_knowledge": not items}
    if system.startswith("ROLE: MERGER"):
        return {"question": "", "answer": "", "outdated_note": "", "conflict": ""}
    if system.startswith("ROLE: REVIEWER"):
        return {"checks": []}
    if system.startswith("ROLE: AUDITOR"):
        return {"items": []}
    if system.startswith("ROLE: LINKER"):
        return {"links": [{"from": "calc: position size", "type": "requires", "to": "pip"},
                          {"from": "rule: always use a stop-loss", "type": "see_also", "to": "calc: position size"}]}
    if system.startswith("ROLE: CARDMAKER"):
        keys = d.re.findall(r"ITEM key=(.+?) ·", user)
        return {"cards": [c for k in keys for c in (
            {"key": k, "type": "basic", "front": f"What is {k}?", "back": "short"},
            {"key": k, "type": "cloze", "text": f"In forex trading the item {k} is {{{{c1::important}}}}."})]}
    if "order the sections of a knowledge base" in system:
        return {"levels": {"Foundations": 1, "Risk management": 2}}
    if "organise topic names" in system:
        return {"map": {"Basics": ["Foundations", "Basics"], "Risk": ["Risk management", "Risk"]}}
    raise AssertionError("unexpected prompt: " + system[:60])


@pytest.fixture
def forex(tmp_path, monkeypatch):
    docs = tmp_path / "Documents"
    (docs / "Forex").mkdir(parents=True)
    (docs / "Forex" / "Forex Basics (2023).md").write_text(BOOK1, encoding="utf-8")
    (docs / "Forex" / "Risk Book (2021).md").write_text(BOOK2, encoding="utf-8")
    monkeypatch.setattr(d, "DOCS", docs)
    monkeypatch.setattr(d.K, "llm_json", fake_llm)
    monkeypatch.setattr(d, "PARALLEL", 2)
    return docs


def run_approve_cards(domain="Forex"):
    d.run(domain)
    d.approve(domain)
    d.run(domain, "cards")


def test_full_run_on_a_trading_domain(forex):
    run_approve_cards()
    out = forex / "_Destileria" / "Forex"
    assert d.profile_for("Forex") == "trading" and not (out / "profile.json").exists()      # chosen by folder name
    st = d.State("Forex")
    assert set(st.items) == {"pip", "calc: position size", "rule: always use a stop-loss"}
    assert {"type": "requires", "to": "pip"} in st.items["calc: position size"]["links"]
    assert len({s["book"] for s in st.items["rule: always use a stop-loss"]["sources"]}) == 2   # both books confirm
    idx = (out / "000_Index.md").read_text(encoding="utf-8")
    assert "profile **trading**" in idx
    assert idx.index("[Basics]") < idx.index("[Risk]")                   # prerequisite topic first
    risk = next((out / "pages").glob("*_risk.md")).read_text(encoding="utf-8")
    assert risk.index("`calc: position size`") < risk.index("`rule: always use a stop-loss`") or "Needs first" in risk
    assert "**Needs first:** [`pip`](001_basics.md)" in risk
    assert "```mermaid" in (out / "map.md").read_text(encoding="utf-8")
    cards = sorted(p.name for p in (out / "_cards").glob("*.json"))
    assert cards == ["001_basics.json", "002_risk.json"]
    assert d.json.loads((out / "_cards" / "002_risk.json").read_text())["id"] == "risk"     # stable Anki id
    assert (out / "Forex_destileria.apkg").exists()
    assert "profile trading" in d.status("Forex")


def test_sample_reads_only_part_and_profile_override_is_remembered(forex, monkeypatch):
    monkeypatch.setattr(d, "SAMPLE", 1)
    d.run("Forex", "extract", "general")
    st = d.State("Forex")
    assert sum(1 for r in st.ledger.values() if r["status"] != "duplicate") == 1
    assert d.profile_for("Forex") == "general"


def test_same_knowledge_under_two_keys_is_merged_and_remembered(forex, monkeypatch):
    def llm(system, user, max_tokens=0):
        if system.startswith("ROLE: LINKER") and "TOPIC: Risk" in user:
            return {"links": [], "same": [["rule: always use a stop-loss", "calc: position size"]]}
        return fake_llm(system, user, max_tokens)
    monkeypatch.setattr(d.K, "llm_json", llm)
    d.run("Forex")
    st = d.State("Forex")
    assert "calc: position size" not in st.items
    assert st.aliases["calc: position size"] == "rule: always use a stop-loss"
    it = st.items["rule: always use a stop-loss"]
    assert any("Risk money" in v["answer"] for v in it["variants"]) or "Risk money" in it["answer"]
    assert d.confirm(st, "calc: position size", "Forex/Other.md", 2024, "x")        # alias still confirms


def test_unknown_kinds_and_topic_spelling_are_normalised(forex):
    d.use_profile("trading")
    st = d.State("Forex")
    k1 = d.add_item(st, {"key": "rsi", "kind": "Psych", "topic": "Trading Psychology", "question": "q", "answer": "a"}, "b", 2020, "c")
    k2 = d.add_item(st, {"key": "fomo", "kind": "stat", "topic": "trading psychology", "question": "q", "answer": "a"}, "b", 2020, "c")
    assert st.items[k1]["kind"] == "psychology" and st.items[k2]["kind"] == "concept"
    assert st.items[k1]["topic"] == st.items[k2]["topic"] == "Trading Psychology"


def test_off_topic_items_stay_out_of_pages_and_cards(forex, monkeypatch):
    def llm(system, user, max_tokens=0):
        if system.startswith("ROLE: REVIEWER"):
            return {"checks": [{"key": "pip", "verdict": "off_topic", "problem": "", "correction": ""}]}
        return fake_llm(system, user, max_tokens)
    monkeypatch.setattr(d.K, "llm_json", llm)
    d.run("Forex")
    out = forex / "_Destileria" / "Forex"
    assert "off_topic" in d.State("Forex").items["pip"]["flags"]
    assert "`pip`" not in "".join(p.read_text(encoding="utf-8") for p in (out / "pages").glob("*.md"))
    assert "Not about this domain" in (out / "review.md").read_text(encoding="utf-8")


def test_second_look_adds_what_the_first_pass_missed(forex, monkeypatch):
    def llm(system, user, max_tokens=0):
        if system.startswith("ROLE: AUDITOR") and "pip is the smallest" in user and "KEYS ALREADY IN THE BASE:\npip" in user:
            return {"items": [{"key": "concept: pip value", "kind": "concept", "topic": "Basics",
                               "question": "Why know the pip value?", "answer": "It turns chart distance into money risk."}]}
        return fake_llm(system, user, max_tokens)
    monkeypatch.setattr(d.K, "llm_json", llm)
    d.run("Forex", "extract")
    assert "concept: pip value" in d.State("Forex").items


def test_items_become_small_cards_cached_with_stable_ids(forex, monkeypatch):
    run_approve_cards()
    out = forex / "_Destileria" / "Forex"
    cards = [c for f in sorted((out / "_cards").glob("*.json")) for c in d.json.loads(f.read_text())["cards"]]
    assert len(cards) == 6                                            # 3 items × 2 small cards
    assert {c["type"] for c in cards} == {"basic", "cloze"}
    assert "pip#0" in {c["guid"] for c in cards} and "pip#1" in {c["guid"] for c in cards}
    first = next(c for c in cards if c["guid"] == "calc: position size#0")
    assert "100 / (20 x 10)" in first["back"]                         # the example stays as context on the first card
    calls = []
    monkeypatch.setattr(d.K, "llm_json", lambda s, u, max_tokens=0: calls.append(s[:20]) or fake_llm(s, u, max_tokens))
    d.run("Forex", "cards")
    assert not any(c.startswith("ROLE: CARDMAKER") for c in calls)    # unchanged items: no new LLM calls


def test_card_screens_catch_typical_bad_cards():
    bad = {
        "answer_too_long": {"type": "basic", "front": "RSI: what does it measure?", "back": " ".join(["word"] * 25)},
        "yes_no": {"type": "basic", "front": "Is a stop-loss necessary in forex?", "back": "yes"},
        "ambiguous_reference": {"type": "basic", "front": "What does it return?", "back": "a list"},
        "needs_the_source": {"type": "basic", "front": "What does the author recommend for risk?", "back": "1%"},
        "compound": {"type": "basic", "front": "What is RSI and how is it used?", "back": "an oscillator"},
        "answer_in_question": {"type": "basic", "front": "Which oscillator is called momentum oscillator RSI?",
                               "back": "momentum oscillator RSI"},
        "trivial_cloze": {"type": "cloze", "text": "{{c1::The}} pip is the smallest price move of a pair."},
        "cloze_no_context": {"type": "cloze", "text": "pip is {{c1::small}}"},
    }
    for want, card in bad.items():
        assert want in d.card_problems(card), (want, d.card_problems(card))
    good = [{"type": "basic", "front": "RSI: above which value is a market usually called overbought?", "back": "70"},
            {"type": "cloze", "text": "For EUR/USD one pip is {{c1::0.0001}}."}]
    assert all(d.card_problems(c) == [] for c in good)


def test_bad_cards_go_back_once_and_are_repaired(forex, monkeypatch):
    seen = []

    def llm(system, user, max_tokens=0):
        if system.startswith("ROLE: CARDMAKER"):
            keys = d.re.findall(r"ITEM key=(.+?) ·", user)
            return {"cards": [{"key": k, "type": "basic", "front": "Is this important?", "back": "yes"} for k in keys]}
        if system.startswith("ROLE: CARDCHECK"):
            seen.append(user)
            keys = sorted(set(d.re.findall(r"ITEM key=(.+?) ·", user)))
            return {"cards": [{"key": k, "type": "basic", "front": f"Forex: what is the rule for {k}?", "back": "see item"}
                              for k in keys]}
        return fake_llm(system, user, max_tokens)
    monkeypatch.setattr(d.K, "llm_json", llm)
    run_approve_cards()
    out = forex / "_Destileria" / "Forex"
    assert seen and "yes_no" in seen[0] and "ambiguous_reference" in seen[0]
    cards = [c for f in (out / "_cards").glob("*.json") for c in d.json.loads(f.read_text())["cards"]]
    assert cards and all(c["front"].startswith("Forex: what is the rule") for c in cards)
    rep = (out / "cards_report.md").read_text(encoding="utf-8")
    assert "went back to the model once" in rep and "Examples of cards repaired" in rep


def test_batches_one_book_then_review_then_decision(forex, monkeypatch):
    monkeypatch.setattr(d, "BOOKS_LIMIT", 1)
    d.run("Forex")
    out = forex / "_Destileria" / "Forex"
    st = d.State("Forex")
    pend = d._batches(st)["pending"]
    assert pend and pend["n"] == 1 and len(pend["books"]) == 1 and "Forex Basics" in pend["label"]  # newest book first
    assert {r["book"] for r in st.ledger.values()} == {"Forex/Forex Basics (2023).md"}              # only that book
    rep = (out / "batch_latest.md").read_text(encoding="utf-8")
    assert "waits for your decision" in rep and "## New knowledge (" in rep and "Pretraži knjige" in rep
    assert not (out / "_cards").exists()                                  # no cards before the decision
    with pytest.raises(SystemExit):                                       # next batch is blocked until a decision
        d.run("Forex")
    assert "approved" in d.approve("Forex")
    d.run("Forex")                                                        # batch 2 = the second book
    st = d.State("Forex")
    assert d._batches(st)["pending"]["n"] == 2
    n_items = len(st.items)
    assert "undone" in d.reject("Forex")                                 # undo batch 2
    st = d.State("Forex")
    assert {r["book"] for r in st.ledger.values()} == {"Forex/Forex Basics (2023).md"}
    assert len(st.items) <= n_items and d._batches(st)["pending"] is None
    assert [h["decision"] for h in d._batches(st)["history"]] == ["approved", "undone"]


def test_mind_map_puts_options_under_their_command(forex):
    d.use_profile("tech")
    st = d.State("Forex")
    base = {"examples": [], "variants": [], "sources": [{"book": "b"}], "flags": [], "verify": [], "origin": "books"}
    for k, kind in (("ls", "command"), ("ls -l", "option"), ("ls -a", "option"), ("rule: x", "rule")):
        st.items[k] = dict(base, key=k, kind=kind, topic="Files", question=f"q {k}", answer=f"a {k}", links=[])
    st.items["rule: x"]["links"] = [{"type": "part_of", "to": "ls"}]
    par = d._parents(st.items)
    assert par == {"ls -l": "ls", "ls -a": "ls", "rule: x": "ls"}
    mp = {"Files": ("Filesystem", "Files")}
    f = d.write_mindmap(st, d.learning_order(st, mp), mp)
    html = f.read_text(encoding="utf-8")
    assert "echarts" in html and '"parent": "ls"' in html and "__DATA__" not in html


def test_new_knowledge_area_with_a_drafted_profile(forex, monkeypatch, tmp_path):
    prof_dir = tmp_path / "profiles"
    import shutil
    shutil.copytree(d.PROFILES_DIR, prof_dir)
    monkeypatch.setattr(d, "PROFILES_DIR", prof_dir)
    monkeypatch.setenv("INPUT_DIR", str(tmp_path / "Input_Books"))
    draft = "\n".join(["# Profile: x", "", "## SETTINGS", "match: medicine, medicina, medical",
                       "kinds: term, disease, drug, dosage_rule, warning", "verify: none", "docs: none", "",
                       "## RULES", "- No treatment advice for a person."])
    monkeypatch.setattr(d.K, "llm_json", lambda s, u, max_tokens=0: {"profile": draft})
    out = d.new_domain("Medicine", make_profile=True)
    assert (tmp_path / "Input_Books" / "Medicine").is_dir() and (forex / "Medicine").is_dir()
    assert (prof_dir / "medicine.md").read_text().startswith("# Profile: medicine – Medicine")
    assert d.profile_for("Medicine") == "medicine" and "medicine" in d.list_profiles()
    assert d.match_profile("Medicina_2025") == "medicine"
    assert "new profile 'medicine'" in out
    # the LLM does not answer → a copy of 'general' to edit
    monkeypatch.setattr(d.K, "llm_json", lambda s, u, max_tokens=0: (_ for _ in ()).throw(OSError("down")))
    out = d.new_domain("Military History", make_profile=True)
    assert "copy of 'general'" in out and (prof_dir / "military_history.md").exists()
