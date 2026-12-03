import re

from claude_stub import docs_site


def read(path):
    return path.read_text(encoding="utf-8")


def nav_of(page: str) -> str:
    return re.search(r"<nav.*?</nav>", page, re.S).group(0)


def test_site_has_the_two_document_pages_linked_by_relative_paths(tmp_path):
    # 站点发布在 https://<账号>.github.io/claude-stub/ 这样的子路径下，页面之间的链接只能是相对的。
    written = sorted(path.relative_to(tmp_path).as_posix() for path in docs_site.build(tmp_path))

    assert written == ["index.html", "qa.html"]
    readme, qa = read(tmp_path / "index.html"), read(tmp_path / "qa.html")
    assert "<h1>claude-stub</h1>" in readme
    assert "<h1>常见问题</h1>" in qa
    assert 'href="./qa.html"' in nav_of(readme)
    assert 'href="./"' in nav_of(qa)
    assert 'aria-current="page">使用说明</a>' in nav_of(readme)
    assert 'aria-current="page">常见问题</a>' in nav_of(qa)
    assert not re.search(r'href="/', readme + qa)


def test_site_pages_use_the_console_styles_and_have_no_ledger(tmp_path):
    docs_site.build(tmp_path)

    for name in ("index.html", "qa.html"):
        page = read(tmp_path / name)
        assert page.count("<style>") == 1
        assert ".doc-body table" in page
        assert "账本" not in nav_of(page)
