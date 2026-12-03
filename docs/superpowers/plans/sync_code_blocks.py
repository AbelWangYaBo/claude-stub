"""刷新实现计划里“产出代码”块的正文，并逐块核对。

在仓库根目录执行：

    uv run python docs/superpowers/plans/sync_code_blocks.py           # 刷新并核对
    uv run python docs/superpowers/plans/sync_code_blocks.py --check   # 只核对，不改文件

块的正文就是对应文件的当前内容。围栏长度取正文里最长的反引号串加一，至少三个；闭合围栏按同样的长度整行匹配。
不能图省事用“任意三个以上反引号”去找闭合：README 这类正文里带代码围栏的文件，会在第一个内部围栏处提前截断，
旧内容的后半段留在文档里，每同步一次就多堆一份。
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PLAN = Path(__file__).with_name("2026-12-03-claude-official-stub.md")
HEADER = re.compile(r"\*\*产出代码\*\* `([^`]+)`\n\n(`{3,})[a-z]*\n")
LANGUAGES = {"py": "python", "html": "html", "md": "markdown", "toml": "toml", "yml": "yaml"}


def fence_for(body: str) -> str:
    return "`" * max(3, max((len(m.group(0)) for m in re.finditer(r"`{3,}", body)), default=0) + 1)


def block_for(rel: str) -> str:
    body = (ROOT / rel).read_text(encoding="utf-8").rstrip("\n")
    fence = fence_for(body)
    language = LANGUAGES.get(rel.rsplit(".", 1)[-1], "")
    return f"**产出代码** `{rel}`\n\n{fence}{language}\n{body}\n{fence}\n"


def parse(text: str) -> list[tuple[int, int, str]]:
    """顺序解析每个代码块，返回（起点，终点，文件路径）。结构不对就报出是哪个块。"""
    blocks, pos = [], 0
    while True:
        header = HEADER.search(text, pos)
        if header is None:
            return blocks
        close = re.search(r"\n" + re.escape(header.group(2)) + r"\n", text[header.end():])
        if close is None:
            raise ValueError(f"{header.group(1)} 的代码块没有找到同样长度的闭合围栏")
        end = header.end() + close.end()
        blocks.append((header.start(), end, header.group(1)))
        pos = end


def sync(text: str, check_only: bool) -> tuple[str, list[str]]:
    """刷新各个代码块，返回（新文本，问题清单）。"""
    problems = []
    blocks = parse(text)
    if not blocks:
        return text, ["文档里没有找到任何代码块"]
    for start, end, rel in reversed(blocks):
        if not (ROOT / rel).is_file():
            problems.append(f"{rel} 这个文件不存在")
            continue
        if not check_only:
            text = text[:start] + block_for(rel) + text[end:]
    blocks = parse(text)
    seen = [rel for _, _, rel in blocks]
    problems += [f"{rel} 的代码块出现了 {seen.count(rel)} 次" for rel in sorted(set(seen)) if seen.count(rel) > 1]
    for (_, end, rel), (next_start, _, _) in zip(blocks, blocks[1:]):
        gap = text[end:next_start]
        if gap.strip() and not gap.lstrip().startswith(("---", "#")):
            problems.append(f"{rel} 的代码块后面有不明内容：{gap.strip()[:40]!r}")
    # 文档类文件的小标题只能出现在它自己的代码块里。出现在块以外，就是旧内容没被替换干净。
    outside, pos = [], 0
    for start, end, _ in blocks:
        outside.append(text[pos:start])
        pos = end
    outside.append(text[pos:])
    outside = "\n".join(outside)
    for _, _, rel in blocks:
        if rel.endswith(".md") and (ROOT / rel).is_file():
            for heading in re.findall(r"(?m)^#{1,6} .+$", (ROOT / rel).read_text(encoding="utf-8")):
                if re.search(r"(?m)^" + re.escape(heading) + r"$", outside):
                    problems.append(f"{rel} 的小标题出现在代码块以外：{heading}")
    for start, end, rel in blocks:
        if (ROOT / rel).is_file() and text[start:end] != block_for(rel):
            problems.append(f"{rel} 的代码块与文件不一致")
    return text, problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="只核对，不改文件")
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN, help="要处理的计划文档")
    args = parser.parse_args()
    text = args.plan.read_text(encoding="utf-8")
    try:
        new_text, problems = sync(text, args.check)
    except ValueError as exc:
        print(f"结构有问题：{exc}")
        return 1
    if not args.check and not problems:
        args.plan.write_text(new_text, encoding="utf-8")
    count = len(parse(new_text))
    print(f"{args.plan.name}：{count} 个代码块，{'已刷新并核对' if not args.check and not problems else '核对完成'}，问题 {len(problems)} 个")
    for problem in problems:
        print(f"  - {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
