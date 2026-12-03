"""文档站：把 README.md 和 docs/qa.md 渲染成静态网页，发布到 GitHub Pages。

在仓库根目录执行：

    uv run python -m claude_stub.docs_site

网页写到 SITE_DIR。推送到 GitHub 后，.github/workflows/pages.yml 执行同一条命令并发布。
渲染和样式与控制台的“使用说明”“常见问题”两个页面相同，内容只有 Markdown 文件里的一份。
站点里只有文档，没有账本：数据库和证书在 data/ 下，不进仓库，也不会出现在站点里。
站点发布在仓库自己的子路径下，所以页面之间的链接都是相对路径。
"""
from pathlib import Path

from claude_stub import pages
from claude_stub.config import QA_PATH, README_PATH, ROOT_DIR, SITE_DIR

REPO_URL = "https://github.com/AbelWangYaBo/claude-stub"

# 文档站的页面：标题、生成的文件名、页面上渲染的文件。第一个是站点的首页。
SITE_PAGES = (
    ("使用说明", "index.html", README_PATH),
    ("常见问题", "qa.html", QA_PATH),
)

PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · claude-stub</title>
<style>
{css}
</style>
</head>
<body>
<div class="sheet doc">
  <header class="masthead">
    {nav}
    <p class="sub">内容来自仓库的 <code>{shown}</code>，推送后自动更新。</p>
  </header>
  <article class="doc-body">
{body}  </article>
</div>
</body>
</html>
"""


def nav(current: str) -> str:
    """文档站的导航：两个文档页，外加回到仓库的链接。标出当前页。"""
    links = []
    for title, name, _ in SITE_PAGES:
        href = "./" if name == "index.html" else f"./{name}"
        mark = ' aria-current="page"' if name == current else ""
        links.append(f'<a href="{href}"{mark}>{title}</a>')
    links.append(f'<a href="{REPO_URL}">GitHub 仓库</a>')
    return '<nav class="pages" aria-label="页面">' + "".join(links) + "</nav>"


def build(output_dir: Path = SITE_DIR) -> list[Path]:
    """渲染全部页面，写到 output_dir。返回写出的文件。"""
    written = []
    for title, name, source in SITE_PAGES:
        body = pages.render_markdown(source.read_text(encoding="utf-8"))
        target = output_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            PAGE.format(title=title, css=pages.shared_css(), nav=nav(name), shown=source.relative_to(ROOT_DIR).as_posix(), body=body),
            encoding="utf-8",
        )
        written.append(target)
    return written


def main() -> None:
    for path in build():
        print(f"已生成 {path.relative_to(ROOT_DIR)}")


if __name__ == "__main__":
    main()
