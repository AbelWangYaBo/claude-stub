"""控制台里的文档页面：把仓库里的 Markdown 文件渲染成网页。

“使用说明”渲染 README.md，“常见问题”渲染 docs/qa.md。内容只有文件里的一份，改了文件刷新页面即可。
样式取自账本页 index.html 的 <style>，三处页面共用，样式只写一处。
"""
import html
import re
from pathlib import Path

from markdown_it import MarkdownIt

from claude_stub.config import QA_PATH, README_PATH, ROOT_DIR, STATIC_DIR

# 控制台的三个页面：标题、路径、页面上渲染的文件（None 表示不是文档页）。
PAGES = (
    ("账本", "/", None),
    ("使用说明", "/readme", README_PATH),
    ("常见问题", "/qa", QA_PATH),
)

_markdown = MarkdownIt("commonmark", {"html": False}).enable("table")


def render_markdown(text: str) -> str:
    """Markdown 转 HTML。表格渲染成表格，源文件里的原生 HTML 一律转义。"""
    return _markdown.render(text)


def shared_css() -> str:
    """账本页 index.html 里 <style> 的内容。"""
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return re.search(r"<style>(.*?)</style>", index_html, re.S).group(1)


def nav(active: str) -> str:
    """三个页面共用的导航，标出当前页。"""
    links = [
        f'<a href="{path}"{" aria-current=\"page\"" if path == active else ""}>{title}</a>'
        for title, path, _ in PAGES
    ]
    return '<nav class="pages" aria-label="页面">' + "".join(links) + "</nav>"


def doc_page(active: str, source: Path) -> str:
    """渲染一个文档页。active 是这个页面的路径，source 是要渲染的 Markdown 文件。"""
    title = next(title for title, path, _ in PAGES if path == active)
    shown = html.escape(source.relative_to(ROOT_DIR).as_posix())
    body = render_markdown(source.read_text(encoding="utf-8"))
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · 本地桩账本</title>
<style>
{shared_css()}
</style>
</head>
<body>
<div class="sheet doc">
  <header class="masthead">
    {nav(active)}
    <p class="sub">内容来自 <code>{shown}</code>，改了文件刷新页面即可。</p>
  </header>
  <article class="doc-body">
{body}  </article>
</div>
</body>
</html>
"""
