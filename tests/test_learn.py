import learn


def test_stable_id_is_deterministic():
    assert learn._stable_id("a", "b") == learn._stable_id("a", "b")
    assert learn._stable_id("a", "b") != learn._stable_id("b", "a")


def test_markdown_to_html():
    assert learn._md_html("**bold** and `code`") == "<b>bold</b> and <code>code</code>"


def test_render_code_writes_image(tmp_path):
    name, w, h = learn.render_code("for i in range(3):\n    print(i)", "python", tmp_path)
    assert (tmp_path / name).is_file() and w > 0 and h > 0
