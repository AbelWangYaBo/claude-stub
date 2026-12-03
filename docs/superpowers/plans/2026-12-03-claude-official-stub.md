# Claude Code 官方请求本地桩与流量台账 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 本机冒充 `api.anthropic.com` 应答 Claude Code 的域名预检，把发往它的每个请求和返回完整入库，并提供按天统计、请求日志、网站放行或拦截开关的控制台网页。

**Architecture:** hosts 把 `api.anthropic.com` 指到 127.0.0.1。一个进程开两个监听：443 端口用自签证书冒充该域名（普通用户绑定 `0.0.0.0:443`，再用 `IP_BOUND_IF` 限定回环网卡），39333 端口是控制台。存储是 SQLite，SQLAlchemy 异步读写，表结构由 Alembic 管理。

**Tech Stack:** Python 3.12、uv、FastAPI、uvicorn 0.55、SQLAlchemy 2.1 + aiosqlite、Alembic、cryptography、pytest + pytest-asyncio + httpx、原生 HTML/CSS/JS。

设计文档：`docs/superpowers/specs/2026-12-02-claude-official-stub-design.md`

说明：

- 2026-12-03 起是独立项目，拥有自己的 git 仓库。计划里的步骤不包含提交操作。
- 测试放在 `claude_stub/tests/`，和包放在一起。
- 每个任务末尾的“产出代码”是该任务最终文件的内容，由脚本从实际文件回填。文件改动后运行 `uv run python docs/superpowers/plans/sync_code_blocks.py` 刷新并核对；加 `--check` 只核对不改。

## 文件结构

| 文件 | 职责 |
|---|---|
| `claude_stub/config.py` | 常量：官方域名、端口、路径 |
| `claude_stub/db.py` | 模型 `Site`、`RequestRecord` 和全部读写函数 |
| `claude_stub/certs.py` | 生成自签 CA 和叶证书 |
| `claude_stub/stub.py` | 443 端口的 FastAPI 应用：记录每个请求，`domain_info` 给出应答，其它 404 |
| `claude_stub/console.py` | 39333 端口的 FastAPI 应用：JSON 接口和网页 |
| `claude_stub/static/index.html` | 账本页。三个页面共用的样式也写在这里 |
| `claude_stub/pages.py` | 控制台的文档页面：把 `README.md` 和 `docs/qa.md` 渲染成网页 |
| `claude_stub/docs_site.py` | 文档站：把 `README.md` 和 `docs/qa.md` 渲染成静态网页，发布到 GitHub Pages |
| `docs/qa.md` | 常见问题 |
| `claude_stub/maintenance.py` | 后台维护：把保留窗口之外的请求记录按年归档 |
| `claude_stub/logging_setup.py` | 日志配置 |
| `claude_stub/server.py` | 绑定 443 套接字，组装两个 uvicorn 服务 |
| `claude_stub/__main__.py` | 启动入口 |
| `alembic/env.py`、`alembic/versions/*` | 表结构迁移 |
| `.github/workflows/pages.yml` | 推送后生成并发布文档站 |

---

### Task 1: 依赖与项目配置

**Files:**
- Modify: `pyproject.toml`、`.gitignore`
- Create: `claude_stub/__init__.py`、`claude_stub/config.py`

- [x] **Step 1: 安装依赖**

Run: `uv add fastapi uvicorn cryptography "sqlalchemy[asyncio]" aiosqlite alembic && uv add --dev pytest pytest-asyncio httpx`

- [x] **Step 2: `pyproject.toml` 末尾追加 pytest 配置**

```toml
[tool.pytest.ini_options]
testpaths = ["claude_stub/tests"]
pythonpath = ["."]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

- [x] **Step 3: `.gitignore` 追加一行 `data/`**

- [x] **Step 4: 写 `claude_stub/__init__.py` 和 `claude_stub/config.py`**

- [x] **Step 5: 验证**

Run: `uv run python -c "import claude_stub.config as c; print(c.DB_PATH, c.STUB_PORT)"`
Expected: 打印 `<项目>/data/claude_stub.db 443`

**产出代码** `claude_stub/config.py`

```python
"""常量：路径、官方域名、端口。"""
from pathlib import Path

# 项目根目录。运行数据都放在它下面，项目整体挪位置不需要改任何路径。
ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"
LOG_DIR = ROOT_DIR / "logs"

# Claude Code 域名预检请求发往的官方域名，也是本机服务冒充的域名。
OFFICIAL_HOST = "api.anthropic.com"
# 冒充官方域名的 HTTPS 监听端口。
STUB_PORT = 443
CONSOLE_HOST = "127.0.0.1"
# 控制台端口。按用户要求不用 10000 以内的端口。
CONSOLE_PORT = 39333

DB_PATH = DATA_DIR / "claude_stub.db"
# 保留窗口之外的请求记录按年归档到这里，每个年份一个文件。
ARCHIVE_DIR = DATA_DIR / "archive"
CERT_DIR = DATA_DIR / "certs"
STATIC_DIR = Path(__file__).parent / "static"

# 控制台“使用说明”“常见问题”两个页面渲染的就是这两个文件，GitHub Pages 文档站也是，内容只有文件里的一份。
README_PATH = ROOT_DIR / "README.md"
QA_PATH = ROOT_DIR / "docs" / "qa.md"
# 文档站生成的网页放在这里，由 .github/workflows/pages.yml 发布。不进仓库。
SITE_DIR = ROOT_DIR / "_site"

# 唯一已配置的规则：WebFetch 抓取网页前的域名预检。
DOMAIN_INFO_PATH = "/api/web/domain_info"
PAGE_SIZE = 50
```

---

### Task 2: 存储层

**Files:**
- Test: `claude_stub/tests/__init__.py`、`claude_stub/tests/conftest.py`、`claude_stub/tests/test_db.py`
- Create: `claude_stub/db.py`

- [x] **Step 1: 写测试**（临时数据库，建表只在测试里做；覆盖新建和更新网站、拦截开关、按类型汇总、按天列表、筛选和分页、完整记录、建表检查）
- [x] **Step 2: 运行确认失败**

Run: `uv run pytest claude_stub/tests/test_db.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'claude_stub.db'`

- [x] **Step 3: 写实现**
- [x] **Step 4: 运行确认通过**

Run: `uv run pytest claude_stub/tests/test_db.py -q`
Expected: `6 passed`

**产出代码** `claude_stub/tests/conftest.py`

```python
"""测试共用：每个测试用独立的临时数据库，建表只在测试里做。"""
import datetime as dt

import pytest

from claude_stub import db


@pytest.fixture
async def temp_db(tmp_path):
    db.configure(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    async with db.engine().begin() as conn:
        await conn.run_sync(db.Base.metadata.create_all)
    yield db
    await db.dispose()


def record(**overrides):
    """一条预检请求记录的默认值，测试按需覆盖。"""
    fields = dict(
        ts=dt.datetime.now(),
        method="GET",
        path="/api/web/domain_info",
        query="domain=astral.sh",
        domain="astral.sh",
        rtype="GET /api/web/domain_info",
        action="allowed",
        status=200,
        rule="domain_info",
        request_headers={"host": "api.anthropic.com"},
        request_body="",
        response_headers={"content-type": "application/json"},
        response_body='{"can_fetch": true}',
        req_bytes=0,
        resp_bytes=17,
        duration_ms=2,
        error=None,
    )
    fields.update(overrides)
    return fields
```

**产出代码** `claude_stub/tests/test_db.py`

```python
import asyncio
import datetime as dt

from sqlalchemy import event, text

from claude_stub import db
from claude_stub.tests.conftest import record

TODAY = dt.date.today().isoformat()


async def test_touch_site_creates_then_updates(temp_db):
    first = await db.touch_site("astral.sh")
    assert (first.host, first.blocked) == ("astral.sh", False)

    second = await db.touch_site("astral.sh")

    assert second.id == first.id
    assert second.last_seen_at >= first.first_seen_at
    assert (await db.list_sites())[0] == 1


async def test_check_count_is_kept_on_the_site_itself(temp_db):
    for _ in range(3):
        await db.touch_site("astral.sh")

    site = (await db.list_sites())[1][0]

    assert (site["host"], site["check_count"]) == ("astral.sh", 3)
    assert (await db.set_blocked("astral.sh", True))["check_count"] == 3


async def test_list_sites_is_paginated_newest_first(temp_db):
    for i in range(150):
        await db.touch_site(f"site{i:03d}.example")

    total, first = await db.list_sites()
    _, second = await db.list_sites(page=2)
    _, hits = await db.list_sites(search="site12")

    assert total == 150
    assert len(first) == db.SITES_PAGE_SIZE
    assert len(second) == 150 - db.SITES_PAGE_SIZE
    assert not {s["host"] for s in first} & {s["host"] for s in second}
    assert first[0]["host"] == "site149.example"
    total_hits, hits = await db.list_sites(search="site12")
    assert total_hits == 10 and len(hits) == 10
    assert await db.list_sites(search="no-such-host") == (0, [])


async def test_site_totals_follow_inserts_toggles_and_deletes_even_outside_the_service(temp_db):
    for i in range(5):
        await db.touch_site(f"site{i}.example")
    await db.set_blocked("site0.example", True)
    assert await db.count_sites() == (5, 1)

    async with db.engine().begin() as connection:  # 绕过服务，直接用 SQL 改表
        await connection.execute(
            text(
                "INSERT INTO sites (host, blocked, first_seen_at, last_seen_at) "
                "VALUES ('manual.example', 1, '2026-01-01 00:00:00.000000', '2026-01-01 00:00:00.000000')"
            )
        )
        await connection.execute(text("UPDATE sites SET blocked = 1 WHERE host = 'site1.example'"))
        await connection.execute(text("UPDATE sites SET blocked = 0 WHERE host = 'site0.example'"))
        await connection.execute(text("DELETE FROM sites WHERE host = 'site2.example'"))

    assert await db.count_sites() == (5, 2)  # 5 个减 1 加 1；被拦截的是 site1 和 manual


async def test_parallel_checks_of_a_new_site_are_all_counted_without_errors(temp_db):
    # Claude Code 在同一轮里并行抓同一个新域名下的几个网址时，对这个域名的预检会同时到达。
    results = await asyncio.gather(*(db.touch_site("new.example") for _ in range(20)), return_exceptions=True)

    assert [result for result in results if isinstance(result, BaseException)] == []
    total, sites = await db.list_sites()
    assert (total, sites[0]["host"], sites[0]["check_count"]) == (1, "new.example", 20)


async def test_site_list_and_totals_use_indexes_instead_of_sorting_or_scanning_every_row(temp_db):
    statements = []

    def capture(_conn, _cursor, statement, parameters, _context, _executemany):
        statements.append((statement, parameters))

    event.listen(db.engine().sync_engine, "before_cursor_execute", capture)
    await db.list_sites(page=2)
    await db.count_sites()
    event.remove(db.engine().sync_engine, "before_cursor_execute", capture)

    async with db.engine().connect() as conn:
        for statement, parameters in statements:
            if "FROM sites" not in statement:
                continue  # 数总数只读计数器，不碰网站表
            for value in parameters:
                statement = statement.replace("?", repr(str(value)), 1)
            plan = " ".join(row[-1] for row in await conn.execute(text("EXPLAIN QUERY PLAN " + statement)))
            assert "USING INDEX ix_sites_last_seen_at" in plan, (statement, plan)
            assert "TEMP B-TREE" not in plan, (statement, plan)


async def test_search_counts_matches_and_fetches_the_page_in_separate_statements(temp_db):
    # 合成一条语句（count(*) OVER ()）时，数据库要先把所有命中的行写进临时文件才能算出总数：
    # 1000 万个网站全部命中时实测临时文件涨到 894 MB。分成两条语句，各扫各的，不产生中间文件。
    statements = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(db.engine().sync_engine, "before_cursor_execute", capture)
    await db.list_sites(search="ite")
    event.remove(db.engine().sync_engine, "before_cursor_execute", capture)

    searched = [statement for statement in statements if "FROM sites" in statement]
    assert len(searched) == 2
    assert all("OVER" not in statement for statement in searched)


async def test_invalid_day_is_treated_as_empty(temp_db):
    await db.record_request(**record())

    assert await db.daily_stats("not-a-date") == {"date": "not-a-date", "total": 0, "types": []}
    assert await db.list_requests("2026-13-40") == (0, [])


async def test_day_queries_use_the_index_instead_of_scanning_every_row(temp_db):
    statements = []

    def capture(_conn, _cursor, statement, parameters, _context, _executemany):
        statements.append((statement, parameters))

    await db.record_request(**record())
    event.listen(db.engine().sync_engine, "before_cursor_execute", capture)
    await db.daily_stats(TODAY)
    await db.list_requests(TODAY)
    await db.list_days()
    event.remove(db.engine().sync_engine, "before_cursor_execute", capture)

    checked = 0
    async with db.engine().connect() as conn:
        for statement, parameters in statements:
            if "FROM requests" not in statement:
                continue
            for value in parameters:
                statement = statement.replace("?", repr(str(value)), 1)
            rows = await conn.execute(text("EXPLAIN QUERY PLAN " + statement))
            plan = " ".join(row[-1] for row in rows)
            assert "ix_requests_ts" in plan, (statement, plan)
            checked += 1
    assert checked >= 4


async def test_schema_matches_models_on_a_current_database(temp_db):
    assert await db.schema_matches_models() == []


async def test_schema_drift_is_reported_with_what_is_missing(temp_db):
    async with db.engine().begin() as conn:
        await conn.execute(text("DROP INDEX ix_requests_ts"))

    assert await db.schema_matches_models() == ["表 requests 缺少索引 ix_requests_ts"]


async def test_set_blocked_round_trip_and_creates_missing_site(temp_db):
    await db.touch_site("astral.sh")
    await db.record_request(**record())

    turned = await db.set_blocked("astral.sh", True)

    assert (turned["host"], turned["blocked"], turned["check_count"]) == ("astral.sh", True, 1)
    assert (await db.set_blocked("astral.sh", False))["blocked"] is False
    assert (await db.set_blocked("never-seen.example", True))["blocked"] is True


async def test_daily_stats_groups_by_type(temp_db):
    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    await db.record_request(**record())
    await db.record_request(**record(rtype="POST /api/x", action="not_configured", status=404, rule=None))
    await db.record_request(**record(ts=dt.datetime.now() - dt.timedelta(days=1)))

    stats = await db.daily_stats(TODAY)
    days = await db.list_days()

    assert stats == {
        "date": TODAY,
        "total": 2,
        "types": [
            {"rtype": "GET /api/web/domain_info", "count": 1},
            {"rtype": "POST /api/x", "count": 1},
        ],
    }
    assert [(d["date"], d["total"], d["types"]) for d in days] == [(TODAY, 2, 2), (yesterday, 1, 1)]


async def test_list_requests_filters_and_pages(temp_db):
    for _ in range(3):
        await db.record_request(**record())
    await db.record_request(
        **record(domain="docs.python.org", rtype="POST /api/x", action="not_configured", status=404, rule=None)
    )

    total, items = await db.list_requests(TODAY)
    page2_total, page2 = await db.list_requests(TODAY, page=2, page_size=3)

    assert total == 4
    assert [item["id"] for item in items] == [4, 3, 2, 1]
    assert "request_body" not in items[0]
    assert (await db.list_requests(TODAY, domain="docs.python.org"))[0] == 1
    assert (await db.list_requests(TODAY, rtype="POST /api/x"))[0] == 1
    assert (page2_total, len(page2)) == (4, 1)
    assert (await db.list_requests("2000-01-01")) == (0, [])


async def test_get_request_returns_full_record_or_none(temp_db):
    await db.record_request(**record())

    detail = await db.get_request(1)

    assert detail["request_headers"] == {"host": "api.anthropic.com"}
    assert detail["response_body"] == '{"can_fetch": true}'
    assert await db.get_request(999) is None
```

**产出代码** `claude_stub/db.py`

```python
"""SQLite 存储：网站和请求记录。

表结构由 Alembic 管理（部署时执行 `uv run alembic upgrade head`），这里只有模型和读写函数。
"""
import datetime as dt
import re
from typing import Any

from sqlalchemy import DDL, JSON, Boolean, DateTime, Integer, Text, event, func, select, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from claude_stub.config import DB_PATH

# 网站列表每页的条数。请求日志每页的条数见 config.PAGE_SIZE。
SITES_PAGE_SIZE = 100

# 网站数量记在 counters 表里，由下面的触发器自动增减。数网站时不用扫描整张表，
# 几百万、几千万个网站也是常数时间。无论是服务写的，还是用 sqlite3 手工改的，计数器都跟着变。
SITES_TOTAL = "sites_total"
SITES_BLOCKED = "sites_blocked"
SITE_COUNTER_SEED = f"INSERT OR IGNORE INTO counters (name, value) VALUES ('{SITES_TOTAL}', 0), ('{SITES_BLOCKED}', 0)"
SITE_COUNTER_TRIGGERS = (
    "CREATE TRIGGER IF NOT EXISTS sites_count_after_insert AFTER INSERT ON sites BEGIN "
    f"UPDATE counters SET value = value + 1 WHERE name = '{SITES_TOTAL}'; "
    f"UPDATE counters SET value = value + (CASE WHEN NEW.blocked THEN 1 ELSE 0 END) WHERE name = '{SITES_BLOCKED}'; "
    "END",
    "CREATE TRIGGER IF NOT EXISTS sites_count_after_update AFTER UPDATE OF blocked ON sites "
    "WHEN NEW.blocked IS NOT OLD.blocked BEGIN "
    f"UPDATE counters SET value = value + (CASE WHEN NEW.blocked THEN 1 ELSE -1 END) WHERE name = '{SITES_BLOCKED}'; "
    "END",
    "CREATE TRIGGER IF NOT EXISTS sites_count_after_delete AFTER DELETE ON sites BEGIN "
    f"UPDATE counters SET value = value - 1 WHERE name = '{SITES_TOTAL}'; "
    f"UPDATE counters SET value = value - (CASE WHEN OLD.blocked THEN 1 ELSE 0 END) WHERE name = '{SITES_BLOCKED}'; "
    "END",
)
SITE_COUNTER_TRIGGER_NAMES = tuple(
    re.search(r"CREATE TRIGGER IF NOT EXISTS (\w+)", trigger).group(1) for trigger in SITE_COUNTER_TRIGGERS
)

SUMMARY_FIELDS = (
    "id",
    "ts",
    "method",
    "path",
    "query",
    "domain",
    "rtype",
    "action",
    "status",
    "rule",
    "req_bytes",
    "resp_bytes",
    "duration_ms",
    "error",
)
DETAIL_FIELDS = SUMMARY_FIELDS + ("request_headers", "request_body", "response_headers", "response_body")


class Base(DeclarativeBase):
    pass


class Site(Base):
    """Claude 想抓取过的一个网站，即预检里出现的主机名。"""

    __tablename__ = "sites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    host: Mapped[str] = mapped_column(Text, unique=True)
    # blocked 上有索引：数“被拦截的网站有几个”时只走被拦截的那几条，网站再多也很快。
    blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"), index=True)
    # 被预检查询过的累计次数。存在网站自己身上，读取时不用去数请求表，请求记录归档后也不会丢。
    check_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    first_seen_at: Mapped[dt.datetime] = mapped_column(DateTime)
    # last_seen_at 上有索引：网站列表按“最近发现”倒序分页，不用每次把整张表排一遍。
    last_seen_at: Mapped[dt.datetime] = mapped_column(DateTime, index=True)


class RequestRecord(Base):
    """到达桩接口的一个 HTTP 请求，连同回给它的响应。"""

    __tablename__ = "requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # ts 上有索引：按天的查询都走它，请求表再大也不用逐行扫描。
    ts: Mapped[dt.datetime] = mapped_column(DateTime, index=True)
    method: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(Text)
    query: Mapped[str | None] = mapped_column(Text)
    domain: Mapped[str | None] = mapped_column(Text, index=True)
    rtype: Mapped[str] = mapped_column(Text)
    # allowed 预检放行；blocked 预检拦截；stub 命中规则但没有放行或拦截的结论；not_configured 404。
    action: Mapped[str] = mapped_column(Text)
    status: Mapped[int] = mapped_column(Integer)
    rule: Mapped[str | None] = mapped_column(Text)
    request_headers: Mapped[dict[str, str] | None] = mapped_column(JSON)
    request_body: Mapped[str | None] = mapped_column(Text)
    response_headers: Mapped[dict[str, str] | None] = mapped_column(JSON)
    response_body: Mapped[str | None] = mapped_column(Text)
    req_bytes: Mapped[int | None] = mapped_column(Integer)
    resp_bytes: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)


class Counter(Base):
    """网站数量的计数器。行里的值由 sites 表上的触发器维护，不在这里手工改。"""

    __tablename__ = "counters"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


# 建表时顺带放入计数器的两行，并挂上维护它们的触发器。
event.listen(Counter.__table__, "after_create", DDL(SITE_COUNTER_SEED))
for _trigger in SITE_COUNTER_TRIGGERS:
    event.listen(Site.__table__, "after_create", DDL(_trigger))


_engine: AsyncEngine | None = None
_sessions: async_sessionmaker[AsyncSession] | None = None


def configure(db_url: str | None = None) -> str:
    """创建引擎和会话工厂，返回实际使用的数据库 URL。"""
    global _engine, _sessions
    _engine = create_async_engine(db_url or f"sqlite+aiosqlite:///{DB_PATH}")
    _sessions = async_sessionmaker(_engine, expire_on_commit=False)

    @event.listens_for(_engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    return _engine.url.render_as_string(hide_password=False)


def engine() -> AsyncEngine:
    if _engine is None:
        raise RuntimeError("数据库尚未 configure()")
    return _engine


def sessions() -> async_sessionmaker[AsyncSession]:
    if _sessions is None:
        raise RuntimeError("数据库尚未 configure()")
    return _sessions


async def dispose() -> None:
    if _engine is not None:
        await _engine.dispose()


def normalize_host(host: str) -> str:
    return host.strip().rstrip(".").lower()


def day_range(day: str) -> tuple[dt.datetime, dt.datetime] | None:
    """'YYYY-MM-DD' 对应的 [当天零点, 次日零点)。日期不合法时返回 None。"""
    try:
        start = dt.datetime.fromisoformat(day) if len(day) == 10 else None
    except ValueError:
        start = None
    return None if start is None else (start, start + dt.timedelta(days=1))


async def schema_matches_models() -> list[str]:
    """只读检查：数据库里的表、列、索引和模型一致。返回不一致的地方，空列表表示一致。"""
    problems = []
    async with sessions()() as session:
        object_names = {
            kind: {row[0] for row in await session.execute(text(f"SELECT name FROM sqlite_master WHERE type = '{kind}'"))}
            for kind in ("table", "index", "trigger")
        }
        for table in Base.metadata.sorted_tables:
            columns = [row[1] for row in await session.execute(text(f"PRAGMA table_info({table.name})"))]
            if not columns:
                problems.append(f"缺少表 {table.name}")
                continue
            missing = [column.name for column in table.columns if column.name not in columns]
            if missing:
                problems.append(f"表 {table.name} 缺少列 {', '.join(missing)}")
            problems += [
                f"表 {table.name} 缺少索引 {index.name}"
                for index in table.indexes
                if index.name not in object_names["index"]
            ]
        # 计数器的两行和维护它们的触发器不在模型里，单独核对。
        problems += [
            f"缺少触发器 {name}" for name in SITE_COUNTER_TRIGGER_NAMES if name not in object_names["trigger"]
        ]
        if "counters" in object_names["table"]:
            counter_rows = {row[0] for row in await session.execute(text("SELECT name FROM counters"))}
            problems += [
                f"表 counters 缺少行 {name}" for name in (SITES_TOTAL, SITES_BLOCKED) if name not in counter_rows
            ]
    return problems


def site_summary(site: Site, check_count: int | None = None) -> dict[str, Any]:
    return {
        "host": site.host,
        "blocked": site.blocked,
        "first_seen_at": site.first_seen_at,
        "last_seen_at": site.last_seen_at,
        "check_count": site.check_count if check_count is None else check_count,
    }


async def _find_or_new_site(session: AsyncSession, host: str, now: dt.datetime) -> Site:
    site = (await session.execute(select(Site).where(Site.host == host))).scalar_one_or_none()
    if site is None:
        site = Site(host=host, first_seen_at=now, last_seen_at=now, check_count=0)
        session.add(site)
    return site


async def touch_site(host: str) -> Site:
    """记一次预检：网站不存在就新建（默认放行），存在则累加被查询次数并更新最近发现时间。

    新建和累加是同一条 UPSERT 语句。同一个新网站的多个预检同时到达时，不会出现两个请求都判断
    “还没有这个网站”、其中一个插入时撞上唯一约束的情况。
    """
    now = dt.datetime.now()
    statement = (
        sqlite_insert(Site)
        .values(host=host, first_seen_at=now, last_seen_at=now, check_count=1)
        .on_conflict_do_update(
            index_elements=[Site.host],
            set_={"last_seen_at": now, "check_count": Site.check_count + 1},
        )
    )
    async with sessions()() as session:
        await session.execute(statement)
        await session.commit()
        return (await session.execute(select(Site).where(Site.host == host))).scalar_one()


async def set_blocked(host: str, blocked: bool) -> dict[str, Any]:
    """设置是否拦截；网站还没出现过则新建。返回和控制台列表同结构的字典。"""
    async with sessions()() as session:
        site = await _find_or_new_site(session, host, dt.datetime.now())
        site.blocked = blocked
        await session.commit()
        return site_summary(site)


async def record_request(**fields) -> None:
    async with sessions()() as session:
        session.add(RequestRecord(**fields))
        await session.commit()


async def list_days(days: int = 30) -> list[dict[str, Any]]:
    """最近若干天里有记录的日子：日期、请求数、类型数，日期降序。"""
    day = func.date(RequestRecord.ts)
    since = dt.datetime.now() - dt.timedelta(days=days)
    async with sessions()() as session:
        rows = await session.execute(
            select(
                day.label("date"),
                func.count().label("total"),
                func.count(func.distinct(RequestRecord.rtype)).label("types"),
            )
            .where(RequestRecord.ts >= since)
            .group_by(day)
            .order_by(day.desc())
        )
        return [dict(row) for row in rows.mappings()]


async def daily_stats(day: str) -> dict[str, Any]:
    """某天的请求数，以及按请求类型的次数，次数降序。"""
    bounds = day_range(day)
    if bounds is None:
        return {"date": day, "total": 0, "types": []}
    async with sessions()() as session:
        total = await session.scalar(_count_on(*bounds)) or 0
        rows = await session.execute(
            select(RequestRecord.rtype, func.count().label("count"))
            .where(*_on_day(*bounds))
            .group_by(RequestRecord.rtype)
            .order_by(func.count().desc(), RequestRecord.rtype)
        )
        return {"date": day, "total": total, "types": [{"rtype": rtype, "count": count} for rtype, count in rows]}


async def list_sites(search: str = "", page: int = 1, page_size: int = SITES_PAGE_SIZE) -> tuple[int, list[dict[str, Any]]]:
    """网站列表，最近发现降序，分页。返回（总数，本页的网站）。

    不带搜索时，总数读计数器，不碰网站表。
    带搜索时只能把主机名扫一遍，网站多的时候一次要好几秒。数总数和取本页是两条语句，各扫各的。
    不合成一条：合成之后数据库要先把所有命中的行攒进临时文件才能算出总数，命中的行越多越占磁盘。
    """
    window = (page - 1) * page_size
    ordered = select(Site).order_by(Site.last_seen_at.desc(), Site.id.desc())
    async with sessions()() as session:
        if search:
            matching = Site.host.contains(search)
            total = await session.scalar(select(func.count()).where(matching)) or 0
            sites = (await session.execute(ordered.where(matching).offset(window).limit(page_size))).scalars()
        else:
            total, _ = await _site_counters(session)
            sites = (await session.execute(ordered.offset(window).limit(page_size))).scalars()
        return total, [site_summary(site) for site in sites]


async def _site_counters(session: AsyncSession) -> tuple[int, int]:
    values = dict(
        (
            await session.execute(select(Counter.name, Counter.value).where(Counter.name.in_((SITES_TOTAL, SITES_BLOCKED))))
        ).all()
    )
    return values.get(SITES_TOTAL, 0), values.get(SITES_BLOCKED, 0)


async def count_sites() -> tuple[int, int]:
    """全部网站的总数，和其中被拦截的数量。读的是自动维护的计数器，网站再多都是常数时间。"""
    async with sessions()() as session:
        return await _site_counters(session)


def _on_day(start: dt.datetime, end: dt.datetime) -> tuple:
    """按时间范围选出某天的记录。范围条件能走上 ts 的索引；写成 date(ts) = 某天 则用不上。"""
    return RequestRecord.ts >= start, RequestRecord.ts < end


def _count_on(start: dt.datetime, end: dt.datetime):
    return select(func.count()).where(*_on_day(start, end))


def _request_dict(record: RequestRecord, fields: tuple[str, ...]) -> dict[str, Any]:
    return {name: getattr(record, name) for name in fields}


async def list_requests(
    day: str, rtype: str | None = None, domain: str | None = None, page: int = 1, page_size: int = 50
) -> tuple[int, list[dict[str, Any]]]:
    """某天的请求日志，时间降序，不含头和体，分页。返回（总数，本页记录）。"""
    bounds = day_range(day)
    if bounds is None:
        return 0, []
    conditions = list(_on_day(*bounds))
    if rtype:
        conditions.append(RequestRecord.rtype == rtype)
    if domain:
        conditions.append(RequestRecord.domain == domain)
    async with sessions()() as session:
        total = await session.scalar(select(func.count()).where(*conditions)) or 0
        rows = await session.execute(
            select(RequestRecord)
            .where(*conditions)
            .order_by(RequestRecord.ts.desc(), RequestRecord.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return total, [_request_dict(record, SUMMARY_FIELDS) for record in rows.scalars()]


async def get_request(request_id: int) -> dict[str, Any] | None:
    """单条请求的完整记录，含头和体。"""
    async with sessions()() as session:
        record = await session.get(RequestRecord, request_id)
        return None if record is None else _request_dict(record, DETAIL_FIELDS)
```

---

### Task 3: 证书

**Files:**
- Test: `claude_stub/tests/test_certs.py`
- Create: `claude_stub/certs.py`

- [x] **Step 1: 写测试**（CA 只生成一次、叶证书每次重新生成、私钥权限 0600、叶证书由 CA 签发且 SAN 是指定主机名）
- [x] **Step 2: 运行确认失败**

Run: `uv run pytest claude_stub/tests/test_certs.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'claude_stub.certs'`

- [x] **Step 3: 写实现**
- [x] **Step 4: 运行确认通过**

Run: `uv run pytest claude_stub/tests/test_certs.py -q`
Expected: `3 passed`

**产出代码** `claude_stub/tests/test_certs.py`

```python
import datetime as dt

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from claude_stub import certs


def load(path):
    return x509.load_pem_x509_certificate(path.read_bytes())


def test_ensure_reuses_ca_and_regenerates_leaf(tmp_path):
    first = certs.ensure(tmp_path, "api.anthropic.com")
    ca_pem = first["ca"].read_bytes()
    leaf_pem = first["leaf"].read_bytes()

    second = certs.ensure(tmp_path, "api.anthropic.com")

    assert second["ca"].read_bytes() == ca_pem
    assert second["leaf"].read_bytes() != leaf_pem


def test_private_keys_are_readable_only_by_the_owner(tmp_path):
    paths = certs.ensure(tmp_path, "api.anthropic.com")

    for name in ("ca_key", "leaf_key"):
        assert oct(paths[name].stat().st_mode & 0o777) == "0o600", name


def test_leaf_is_issued_by_ca_for_the_hostname(tmp_path):
    paths = certs.ensure(tmp_path, "api.anthropic.com")

    ca_cert = x509.load_pem_x509_certificate(paths["ca"].read_bytes())
    leaf_cert = x509.load_pem_x509_certificate(paths["leaf"].read_bytes())

    leaf_cert.verify_directly_issued_by(ca_cert)
    san = leaf_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert san.get_values_for_type(x509.DNSName) == ["api.anthropic.com"]


def test_certificates_cover_thirty_years_without_a_restart(tmp_path):
    paths = certs.ensure(tmp_path, "api.anthropic.com")
    now = dt.datetime.now(dt.timezone.utc)
    thirty_years = dt.timedelta(days=365 * 30)

    leaf, ca = load(paths["leaf"]), load(paths["ca"])

    assert leaf.not_valid_after_utc - now > thirty_years
    assert ca.not_valid_after_utc >= leaf.not_valid_after_utc
    assert paths["ca_renewed"] is False


def test_short_lived_ca_is_replaced_at_startup(tmp_path):
    # 旧版本留下的 CA 只有一年，签不出覆盖 30 年的叶证书，启动时要自动换新。
    paths = certs.ensure(tmp_path, "api.anthropic.com")
    short_cert, short_key = certs._build_ca(dt.datetime.now(dt.timezone.utc), days=365)
    paths["ca"].write_bytes(short_cert.public_bytes(serialization.Encoding.PEM))
    certs._write_private(paths["ca_key"], certs._private_pem(short_key))
    short_pem = paths["ca"].read_bytes()

    paths = certs.ensure(tmp_path, "api.anthropic.com")

    assert paths["ca_renewed"] is True
    ca_pem = paths["ca"].read_bytes()
    # 新的 CA 排在文件最前面，叶证书由它签发。
    now = dt.datetime.now(dt.timezone.utc)
    assert load(paths["ca"]).not_valid_after_utc - now > dt.timedelta(days=365 * 30)
    load(paths["leaf"]).verify_directly_issued_by(load(paths["ca"]))
    assert short_pem.strip() not in paths["leaf"].read_bytes()
    # 旧的 CA 留在文件里：换新之前启动的 Claude Code 会话仍然信任它，不用重开。
    assert short_pem.strip() in ca_pem
    assert not certs.ensure(tmp_path, "api.anthropic.com")["ca_renewed"]  # 再启动不会又换一次
    assert certs.ensure(tmp_path, "api.anthropic.com")["ca"].read_bytes() == ca_pem
```

**产出代码** `claude_stub/certs.py`

```python
"""生成本地 CA 和冒充官方域名用的叶证书。"""
import datetime as dt
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_CERT = "ca.pem"
CA_KEY = "ca-key.pem"
LEAF_CERT = "leaf.pem"
LEAF_KEY = "leaf-key.pem"

# 服务要能不间断运行 30 年，证书有效期必须盖住这个时长并留出余量。叶证书只在启动时签发，
# 所以它的有效期本身就要超过 30 年。
CA_DAYS = 365 * 40
LEAF_DAYS = 365 * 35
# CA 的剩余有效期不够再签一张完整有效期的叶证书时，启动时就换一个新的。
RENEWAL_MARGIN = dt.timedelta(days=30)


def _key_usage(**flags) -> x509.KeyUsage:
    base = dict(
        digital_signature=False,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        key_cert_sign=False,
        crl_sign=False,
        encipher_only=False,
        decipher_only=False,
    )
    return x509.KeyUsage(**(base | flags))


def _private_pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    )


def _write_private(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    path.chmod(0o600)


def _build_ca(now: dt.datetime, days: int = CA_DAYS) -> tuple[x509.Certificate, rsa.RSAPrivateKey]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "claude-stub local CA")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_key_usage(key_cert_sign=True, crl_sign=True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return cert, key


def _build_leaf(
    ca_cert: x509.Certificate, ca_key: rsa.RSAPrivateKey, hostname: str, now: dt.datetime
) -> tuple[x509.Certificate, rsa.RSAPrivateKey]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=LEAF_DAYS))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(_key_usage(digital_signature=True, key_encipherment=True), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_cert.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    return cert, key


def ensure(certs_dir: Path, hostname: str) -> dict:
    """保证 CA 和叶证书都在，返回四个文件的路径，外加 ca_renewed 表示这次有没有换新的 CA。

    CA 在缺失时生成，在剩余有效期不够签一张完整有效期的叶证书时换新；叶证书每次重新生成，
    SAN 就是 hostname，所以换了域名重启即可。
    """
    certs_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "ca": certs_dir / CA_CERT,
        "ca_key": certs_dir / CA_KEY,
        "leaf": certs_dir / LEAF_CERT,
        "leaf_key": certs_dir / LEAF_KEY,
    }
    now = dt.datetime.now(dt.timezone.utc)
    have_ca = paths["ca"].exists() and paths["ca_key"].exists()
    ca_renewed = False
    previous = b""
    if have_ca:
        previous = paths["ca"].read_bytes()
        remaining = x509.load_pem_x509_certificate(previous).not_valid_after_utc - now
        ca_renewed = remaining < dt.timedelta(days=LEAF_DAYS) + RENEWAL_MARGIN
    if ca_renewed or not have_ca:
        ca_cert, ca_key = _build_ca(now)
        ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
        _write_private(paths["ca_key"], _private_pem(ca_key))
        # 换新时把旧的 CA 留在文件里。换新之前启动的 Claude Code 会话信任的还是旧 CA，所以不用重开。
        # 文件里新 CA 排在最前面，下面读的都是第一个证书。
        paths["ca"].write_bytes(ca_pem + (previous if ca_renewed else b""))
    paths["ca_renewed"] = ca_renewed
    ca_cert = x509.load_pem_x509_certificate(paths["ca"].read_bytes())
    ca_key = serialization.load_pem_private_key(paths["ca_key"].read_bytes(), password=None)
    leaf_cert, leaf_key = _build_leaf(ca_cert, ca_key, hostname, dt.datetime.now(dt.timezone.utc))
    # 叶证书文件里带上 CA，客户端一步就能验到根。
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    paths["leaf"].write_bytes(leaf_cert.public_bytes(serialization.Encoding.PEM) + ca_pem)
    _write_private(paths["leaf_key"], _private_pem(leaf_key))
    return paths
```

---

### Task 4: 桩接口

**Files:**
- Test: `claude_stub/tests/test_stub.py`
- Create: `claude_stub/stub.py`

- [x] **Step 1: 写测试**（新网站放行并完整记录、已拦截返回 `can_fetch: false`、缺 `domain` 回 400、其它请求记录后回 404、数据库故障回 500 并写日志）
- [x] **Step 2: 运行确认失败**

Run: `uv run pytest claude_stub/tests/test_stub.py -q`
Expected: FAIL，`ImportError: cannot import name 'stub' from 'claude_stub'`

- [x] **Step 3: 写实现**
- [x] **Step 4: 运行确认通过**

Run: `uv run pytest claude_stub/tests/test_stub.py -q`
Expected: `7 passed`

**产出代码** `claude_stub/tests/test_stub.py`

```python
import datetime as dt

import httpx
import pytest
from httpx import ASGITransport

from claude_stub import db, stub

TODAY = dt.date.today().isoformat()


@pytest.fixture
async def client(temp_db):
    async with httpx.AsyncClient(
        transport=ASGITransport(app=stub.app), base_url="https://api.anthropic.com"
    ) as client:
        yield client


async def test_domain_info_allows_new_site_and_records_everything(client):
    response = await client.get(
        "/api/web/domain_info", params={"domain": "Astral.sh."}, headers={"user-agent": "claude-cli/2.1.332"}
    )

    assert response.status_code == 200
    assert response.json() == {"can_fetch": True}
    assert [site["host"] for site in (await db.list_sites())[1]] == ["astral.sh"]
    _, items = await db.list_requests(TODAY)
    assert len(items) == 1
    assert (items[0]["rtype"], items[0]["action"], items[0]["status"], items[0]["rule"], items[0]["domain"]) == (
        "GET /api/web/domain_info",
        "allowed",
        200,
        "domain_info",
        "astral.sh",
    )
    detail = await db.get_request(items[0]["id"])
    assert detail["request_headers"]["user-agent"] == "claude-cli/2.1.332"
    assert detail["query"] == "domain=Astral.sh."
    assert detail["response_body"] == '{"can_fetch":true}'


async def test_domain_info_reports_blocked_site(client):
    await db.set_blocked("astral.sh", True)

    response = await client.get("/api/web/domain_info", params={"domain": "astral.sh"})

    assert response.json() == {"can_fetch": False}
    assert (await db.list_requests(TODAY))[1][0]["action"] == "blocked"


async def test_domain_info_without_domain_is_400(client):
    response = await client.get("/api/web/domain_info")

    assert response.status_code == 400


@pytest.mark.parametrize(
    "method,path",
    [("POST", "/api/event_logging/v2/batch"), ("GET", "/api/web/other"), ("PUT", "/api/web/domain_info")],
)
async def test_other_requests_are_recorded_and_answered_404(client, method, path):
    response = await client.request(
        method, path, content=b'{"a": 1}', headers={"content-type": "application/json"}
    )

    assert response.status_code == 404
    _, items = await db.list_requests(TODAY)
    assert len(items) == 1
    assert (items[0]["rtype"], items[0]["action"], items[0]["status"], items[0]["rule"]) == (
        f"{method} {path}",
        "not_configured",
        404,
        None,
    )
    detail = await db.get_request(items[0]["id"])
    assert (detail["request_body"], detail["req_bytes"]) == ('{"a": 1}', 8)


async def test_database_failure_answers_500_and_logs_it(client, monkeypatch, caplog):
    async def broken_touch_site(host):
        raise RuntimeError("disk full")

    monkeypatch.setattr(db, "touch_site", broken_touch_site)
    with caplog.at_level("ERROR", logger="claude_stub.stub"):
        response = await client.get("/api/web/domain_info", params={"domain": "astral.sh"})

    assert response.status_code == 500
    assert "disk full" in caplog.text
    _, items = await db.list_requests(TODAY)
    assert (items[0]["status"], items[0]["action"]) == (500, "stub")
```

**产出代码** `claude_stub/stub.py`

```python
"""443 端口的桩接口：冒充官方域名。

到达这里的每个请求都写入数据库。命中已配置规则的请求给出应答，其它一律 404。
"""
import datetime as dt
import logging
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from claude_stub import db
from claude_stub.config import DOMAIN_INFO_PATH

logger = logging.getLogger("claude_stub.stub")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


async def _domain_info(domain: str | None) -> tuple[dict, int, str]:
    """规则 domain_info：域名入库，按是否被拦截返回 can_fetch。"""
    if not domain:
        return {"error": "missing domain"}, 400, "stub"
    site = await db.touch_site(db.normalize_host(domain))
    allowed = not site.blocked
    return {"can_fetch": allowed}, 200, "allowed" if allowed else "blocked"


@app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def handle(request: Request, path: str) -> JSONResponse:
    received_at = dt.datetime.now()
    body = await request.body()
    started = time.perf_counter()
    domain = request.query_params.get("domain")
    rule, error = None, None
    action = "not_configured"
    if request.method in ("GET", "HEAD") and f"/{path}" == DOMAIN_INFO_PATH:
        rule = "domain_info"
        try:
            payload, status, action = await _domain_info(domain)
        except Exception as exc:  # 数据库故障：记下来回 500，Claude Code 会按预检失败处理
            logger.exception("domain_info 处理失败")
            payload, status, action, error = {"error": "internal error"}, 500, "stub", repr(exc)
    else:
        payload = {"error": "not configured", "method": request.method, "path": f"/{path}"}
        status = 404
    response = JSONResponse(payload, status_code=status)
    duration_ms = round((time.perf_counter() - started) * 1000)
    try:
        await db.record_request(
            ts=received_at,
            method=request.method,
            path=f"/{path}",
            query=request.url.query or None,
            domain=db.normalize_host(domain) if domain else None,
            rtype=f"{request.method} /{path}",
            action=action,
            status=status,
            rule=rule,
            request_headers=dict(request.headers),
            request_body=body.decode("utf-8", "replace"),
            response_headers=dict(response.headers),
            response_body=response.body.decode("utf-8", "replace"),
            req_bytes=len(body),
            resp_bytes=len(response.body),
            duration_ms=duration_ms,
            error=error,
        )
    except Exception:
        logger.exception("请求记录写入失败")
    logger.info("%s -> %s%s", f"{request.method} /{path}", status, f" domain={domain} {action}" if rule else "")
    return response
```

---

### Task 5: 控制台接口和网页

**Files:**
- Test: `claude_stub/tests/test_console.py`
- Create: `claude_stub/console.py`、`claude_stub/static/index.html`

- [x] **Step 1: 写测试**（首页可访问、按天和按类型汇总、日志列表和详情、网站搜索和拦截开关）
- [x] **Step 2: 运行确认失败**

Run: `uv run pytest claude_stub/tests/test_console.py -q`
Expected: FAIL，`ImportError: cannot import name 'console' from 'claude_stub'`

- [x] **Step 3: 写接口实现**
- [x] **Step 4: 写网页**
- [x] **Step 5: 运行确认通过**

Run: `uv run pytest claude_stub/tests/test_console.py -q`
Expected: `4 passed`

**产出代码** `claude_stub/tests/test_console.py`

```python
import datetime as dt

import httpx
import pytest
from httpx import ASGITransport

from claude_stub import console, db
from claude_stub.tests.conftest import record

TODAY = dt.date.today().isoformat()


@pytest.fixture
async def client(temp_db):
    async with httpx.AsyncClient(
        transport=ASGITransport(app=console.app), base_url="http://console.test"
    ) as client:
        yield client


async def test_index_page_is_served(client):
    response = await client.get("/")

    assert response.status_code == 200
    assert "本地桩账本" in response.text


async def test_days_and_stats(client):
    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    for _ in range(3):
        await db.record_request(**record())
    await db.record_request(**record(ts=dt.datetime.now() - dt.timedelta(days=1)))

    days = (await client.get("/api/days")).json()
    stats = (await client.get("/api/stats", params={"date": TODAY})).json()
    default_stats = (await client.get("/api/stats")).json()

    assert [(d["date"], d["total"], d["types"]) for d in days] == [(TODAY, 3, 1), (yesterday, 1, 1)]
    assert (stats["date"], stats["total"], stats["types"]) == (
        TODAY,
        3,
        [{"rtype": "GET /api/web/domain_info", "count": 3}],
    )
    assert default_stats["date"] == TODAY


async def test_requests_list_and_detail(client):
    for _ in range(3):
        await db.record_request(**record())
    await db.record_request(**record(ts=dt.datetime.now() - dt.timedelta(days=1)))

    page = (await client.get("/api/requests")).json()
    other_day = (await client.get("/api/requests", params={"date": "2000-01-01"})).json()
    detail = (await client.get(f"/api/requests/{page['items'][0]['id']}")).json()

    assert (page["total"], len(page["items"])) == (3, 3)
    assert "request_headers" not in page["items"][0]
    assert other_day == {"total": 0, "page": 1, "page_size": 50, "items": []}
    assert detail["response_body"] == '{"can_fetch": true}'
    assert (await client.get("/api/requests/999")).status_code == 404


async def test_sites_search_and_toggle(client):
    await db.touch_site("astral.sh")
    await db.record_request(**record())
    await db.set_blocked("docs.python.org", False)  # 新建一个没被预检过的网站

    sites = (await client.get("/api/sites")).json()
    matches = (await client.get("/api/sites", params={"search": "ASTRAL"})).json()
    turned = (await client.put("/api/sites/astral.sh", json={"blocked": True})).json()
    created = (await client.put("/api/sites/New.example", json={"blocked": True})).json()

    assert (sites["total"], sites["page"], sites["page_size"]) == (2, 1, db.SITES_PAGE_SIZE)
    assert (sites["site_total"], sites["blocked_total"]) == (2, 0)
    assert [(s["host"], s["check_count"]) for s in sites["items"]] == [("docs.python.org", 0), ("astral.sh", 1)]
    assert [s["host"] for s in matches["items"]] == ["astral.sh"]
    assert (turned["host"], turned["blocked"], turned["check_count"]) == ("astral.sh", True, 1)
    assert (created["host"], created["blocked"], created["check_count"]) == ("new.example", True, 0)
```

**产出代码** `claude_stub/console.py`

```python
"""控制台（端口见 config.CONSOLE_PORT）：JSON 接口和网页。"""
import datetime as dt
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from claude_stub import db, pages
from claude_stub.config import PAGE_SIZE, QA_PATH, README_PATH, STATIC_DIR

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def _today() -> str:
    return dt.date.today().isoformat()


@app.get("/")
async def index() -> HTMLResponse:
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(page.replace("<!--NAV-->", pages.nav("/")), headers={"Cache-Control": "no-store"})


@app.get("/readme")
async def readme() -> HTMLResponse:
    return HTMLResponse(pages.doc_page("/readme", README_PATH), headers={"Cache-Control": "no-store"})


@app.get("/qa")
async def qa() -> HTMLResponse:
    return HTMLResponse(pages.doc_page("/qa", QA_PATH), headers={"Cache-Control": "no-store"})


@app.get("/api/days")
async def days() -> list[dict[str, Any]]:
    return await db.list_days()


@app.get("/api/stats")
async def stats(date: str | None = None) -> dict[str, Any]:
    return await db.daily_stats(date or _today())


class BlockUpdate(BaseModel):
    blocked: bool


@app.get("/api/sites")
async def sites(search: str = "", page: int = Query(1, ge=1)) -> dict[str, Any]:
    """一页网站。total 是满足搜索条件的总数；site_total 和 blocked_total 是全部网站的总数和被拦截的数量。"""
    total, items = await db.list_sites(search, page, db.SITES_PAGE_SIZE)
    site_total, blocked_total = await db.count_sites()
    return {
        "total": total,
        "page": page,
        "page_size": db.SITES_PAGE_SIZE,
        "items": items,
        "site_total": site_total,
        "blocked_total": blocked_total,
    }


@app.put("/api/sites/{host}")
async def set_blocked(host: str, body: BlockUpdate) -> dict[str, Any]:
    return await db.set_blocked(db.normalize_host(host), body.blocked)


@app.get("/api/requests")
async def requests(
    date: str | None = None, rtype: str | None = None, domain: str | None = None, page: int = Query(1, ge=1)
) -> dict[str, Any]:
    total, items = await db.list_requests(date or _today(), rtype, domain, page, PAGE_SIZE)
    return {"total": total, "page": page, "page_size": PAGE_SIZE, "items": items}


@app.get("/api/requests/{request_id}")
async def request_detail(request_id: int) -> dict[str, Any]:
    record = await db.get_request(request_id)
    if record is None:
        raise HTTPException(status_code=404, detail="request not found")
    return record
```

**产出代码** `claude_stub/static/index.html`

```html
<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>本地桩账本 · Claude Code → api.anthropic.com</title>
<style>
  :root {
    color-scheme: light dark;
    --paper: #f4efe4;
    --ink: #201c17;
    --ink-2: #6a6154;
    --rule: #d8cebb;
    --rule-strong: #9a8f7a;
    --mark: #e8dec9;
    --allow: #1c6b46;
    --block: #b3261e;
    --serif: "Songti SC", "STSong", "Noto Serif CJK SC", "Source Han Serif SC", serif;
    --sans: "Hiragino Sans GB", "PingFang SC", "Microsoft YaHei", sans-serif;
    --mono: "JetBrains Mono", "SF Mono", Menlo, Consolas, monospace;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --paper: #18191c;
      --ink: #ebe5d8;
      --ink-2: #a59d8e;
      --rule: #2f3137;
      --rule-strong: #5d606a;
      --mark: #26282e;
      --allow: #74d6a6;
      --block: #ff8578;
    }
    body::before {
      filter: invert(1);
    }
  }
  * {
    box-sizing: border-box;
  }
  body {
    margin: 0;
    min-height: 100vh;
    background: var(--paper);
    color: var(--ink);
    font: 15px/1.65 var(--sans);
    font-variant-numeric: tabular-nums;
  }
  body::before {
    content: "";
    position: fixed;
    inset: 0;
    z-index: 0;
    pointer-events: none;
    opacity: 0.5;
    background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='180' height='180'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='2' stitchTiles='stitch'/%3E%3CfeColorMatrix values='0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 .05 0'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E");
  }
  .sheet {
    position: relative;
    z-index: 1;
    max-width: 1280px;
    margin: 0 auto;
    padding: 40px 32px 64px;
  }
  h1,
  h2,
  .big-date {
    margin: 0;
    font-family: var(--serif);
    font-weight: 700;
  }
  h1 {
    font-size: 34px;
    letter-spacing: 0.12em;
    line-height: 1.2;
  }
  h2 {
    font-size: 15px;
    font-weight: 600;
    letter-spacing: 0.24em;
    color: var(--ink-2);
  }
  code,
  .mono {
    font-family: var(--mono);
    font-size: 0.92em;
  }
  .muted {
    color: var(--ink-2);
  }
  button,
  input {
    font: inherit;
    color: inherit;
  }
  button:disabled {
    opacity: 0.3;
    cursor: default;
  }
  button:focus-visible,
  input:focus-visible {
    outline: 2px solid var(--ink);
    outline-offset: 2px;
  }

  .masthead {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    justify-content: space-between;
    gap: 16px 32px;
    padding-bottom: 20px;
    border-bottom: 3px double var(--rule-strong);
  }
  .pages {
    flex-basis: 100%;
    display: flex;
    gap: 22px;
    font-family: var(--serif);
    font-size: 14px;
    font-weight: 600;
    letter-spacing: 0.22em;
  }
  .pages a {
    padding-bottom: 3px;
    border-bottom: 1.5px solid transparent;
    color: var(--ink-2);
    text-decoration: none;
  }
  .pages a:hover,
  .pages a[aria-current="page"] {
    color: var(--ink);
  }
  .pages a[aria-current="page"] {
    border-bottom-color: var(--ink);
  }
  .sub {
    margin: 6px 0 0;
    color: var(--ink-2);
  }
  .tools {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .tools button {
    height: 34px;
    min-width: 34px;
    padding: 0 10px;
    border: 1px solid var(--rule-strong);
    border-radius: 4px;
    background: transparent;
    cursor: pointer;
  }
  #date {
    height: 34px;
    padding: 0 10px;
    border: 1px solid var(--rule-strong);
    border-radius: 4px;
    background: transparent;
    font-family: var(--mono);
  }
  #refresh {
    margin-left: 10px;
    letter-spacing: 0.12em;
  }

  .headline {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    justify-content: space-between;
    gap: 16px 32px;
    padding: 28px 0 20px;
    border-bottom: 1px solid var(--rule);
  }
  .big-date {
    display: flex;
    align-items: baseline;
    gap: 14px;
    font-size: 76px;
    letter-spacing: 0.02em;
    line-height: 0.95;
  }
  .big-date .ym {
    display: flex;
    flex-direction: column;
    font-size: 15px;
    font-weight: 600;
    letter-spacing: 0.18em;
    line-height: 1.6;
    color: var(--ink-2);
  }
  .totals {
    display: flex;
    gap: 36px;
    margin: 0;
  }
  .totals div {
    display: flex;
    flex-direction: column-reverse;
    align-items: flex-end;
  }
  .totals dt {
    font-size: 13px;
    letter-spacing: 0.2em;
    color: var(--ink-2);
  }
  .totals dd {
    margin: 0;
    font-family: var(--serif);
    font-size: 30px;
    font-weight: 700;
    line-height: 1.1;
  }
  .totals dd.alert {
    color: var(--block);
  }

  .columns {
    display: grid;
    grid-template-columns: 280px 1fr;
    gap: 0 40px;
  }
  .days-inner {
    position: sticky;
    top: 0;
    padding: 24px 0;
  }
  .days-head {
    display: grid;
    grid-template-columns: 1fr auto auto;
    gap: 14px;
    padding: 12px 8px 0;
    font-size: 12px;
    letter-spacing: 0.14em;
    color: var(--ink-2);
  }
  .days ol {
    margin: 12px 0 0;
    padding: 0;
    list-style: none;
  }
  .days button {
    display: grid;
    grid-template-columns: 1fr auto auto;
    gap: 14px;
    width: 100%;
    padding: 7px 8px;
    border: 0;
    border-bottom: 1px solid var(--rule);
    background: transparent;
    text-align: left;
    cursor: pointer;
  }
  .days button:hover,
  .days button[aria-current="true"] {
    background: var(--mark);
  }
  .days button[aria-current="true"] {
    font-weight: 700;
  }
  .days .d {
    font-family: var(--mono);
  }
  .days .empty {
    padding: 12px 8px;
  }

  main > section,
  .sheet > section {
    padding: 24px 0;
    border-bottom: 1px solid var(--rule);
  }
  .section-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 16px;
    margin-bottom: 8px;
  }
  .section-head h2 {
    margin-right: auto;
  }

  table.ledger {
    width: 100%;
    border-collapse: collapse;
  }
  .ledger th {
    padding: 6px 10px;
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.14em;
    text-align: left;
    color: var(--ink-2);
    border-bottom: 1px solid var(--rule-strong);
  }
  .ledger td {
    padding: 9px 10px;
    border-bottom: 1px solid var(--rule);
    vertical-align: middle;
  }
  .ledger .num {
    text-align: right;
  }
  .ledger tr.clickable {
    cursor: pointer;
  }
  .ledger tr.clickable:hover td {
    background: var(--mark);
  }
  .empty {
    padding: 26px 10px;
    font-family: var(--serif);
    letter-spacing: 0.1em;
    text-align: center;
    color: var(--ink-2);
  }
  .types td:first-child {
    font-family: var(--mono);
  }
  .bar {
    min-width: 120px;
  }
  .bar i {
    display: block;
    height: 12px;
    margin: 5px 0;
    background: var(--ink);
    opacity: 0.82;
    transform-origin: left;
    animation: grow 0.6s cubic-bezier(0.2, 0.8, 0.2, 1) both;
  }
  .logs td {
    font-size: 14px;
  }
  .t,
  .rtype,
  .host {
    font-family: var(--mono);
  }
  .t {
    color: var(--ink-2);
  }
  tr.detail > td {
    padding: 14px 16px 18px;
    background: var(--mark);
  }
  .detail dl {
    display: grid;
    grid-template-columns: 110px 1fr;
    gap: 4px 16px;
    margin: 0;
  }
  .detail dt {
    font-size: 13px;
    letter-spacing: 0.1em;
    color: var(--ink-2);
  }
  .detail dd {
    margin: 0;
    font-family: var(--mono);
    font-size: 13px;
    white-space: pre-wrap;
    word-break: break-all;
  }

  .mark,
  .seal {
    display: inline-block;
    padding: 2px 6px 2px 9px;
    border: 1.5px solid currentColor;
    border-radius: 3px;
    font-family: var(--serif);
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.22em;
    line-height: 1.5;
    color: var(--allow);
    transform: rotate(-3deg);
  }
  .mark.blocked,
  .seal.blocked {
    color: var(--block);
  }
  .seal {
    background: transparent;
    cursor: pointer;
  }
  .seal:active {
    transform: rotate(-3deg) scale(0.9);
  }
  .pager {
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }
  .pager button {
    padding: 3px 10px;
    border: 1px solid var(--rule-strong);
    border-radius: 4px;
    background: transparent;
    cursor: pointer;
  }
  #q {
    height: 32px;
    width: 240px;
    padding: 0 10px;
    border: 1px solid var(--rule-strong);
    border-radius: 4px;
    background: transparent;
  }

  /* 文档页（使用说明、常见问题）：渲染出来的 Markdown */
  .sheet.doc {
    max-width: 940px;
  }
  .doc-body {
    padding: 8px 0 40px;
  }
  .doc-body h1,
  .doc-body h2,
  .doc-body h3 {
    font-family: var(--serif);
    font-weight: 700;
    color: var(--ink);
  }
  .doc-body h1 {
    margin: 28px 0 14px;
    font-size: 32px;
    letter-spacing: 0.06em;
    line-height: 1.25;
  }
  .doc-body h2 {
    margin: 40px 0 12px;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--rule-strong);
    font-size: 21px;
    letter-spacing: 0.08em;
  }
  .doc-body h3 {
    margin: 26px 0 8px;
    font-size: 17px;
    letter-spacing: 0.06em;
  }
  .doc-body p,
  .doc-body ul,
  .doc-body ol,
  .doc-body blockquote,
  .doc-body pre,
  .doc-body table {
    margin: 0 0 12px;
  }
  .doc-body ul,
  .doc-body ol {
    padding-left: 1.5em;
  }
  .doc-body li {
    margin: 4px 0;
  }
  .doc-body a {
    color: inherit;
    text-underline-offset: 3px;
  }
  .doc-body code {
    padding: 1px 5px;
    border-radius: 3px;
    background: var(--mark);
  }
  .doc-body pre {
    padding: 14px 16px;
    border-radius: 4px;
    background: var(--mark);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  .doc-body pre code {
    padding: 0;
    background: none;
    font-size: 13px;
    line-height: 1.6;
  }
  .doc-body table {
    width: 100%;
    border-collapse: collapse;
  }
  .doc-body th {
    padding: 6px 10px;
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.14em;
    text-align: left;
    color: var(--ink-2);
    border-bottom: 1px solid var(--rule-strong);
  }
  .doc-body td {
    padding: 9px 10px;
    border-bottom: 1px solid var(--rule);
    vertical-align: top;
  }
  .doc-body blockquote {
    padding: 2px 0 2px 16px;
    border-left: 3px solid var(--rule-strong);
    color: var(--ink-2);
  }
  .doc-body hr {
    margin: 24px 0;
    border: 0;
    border-top: 1px solid var(--rule);
  }

  .sheet > * {
    animation: rise 0.55s cubic-bezier(0.2, 0.8, 0.2, 1) both;
  }
  .sheet > *:nth-child(2) {
    animation-delay: 0.06s;
  }
  .sheet > *:nth-child(3) {
    animation-delay: 0.12s;
  }
  .sheet > *:nth-child(4) {
    animation-delay: 0.18s;
  }
  @keyframes rise {
    from {
      opacity: 0;
      transform: translateY(10px);
    }
    to {
      opacity: 1;
      transform: none;
    }
  }
  @keyframes grow {
    from {
      transform: scaleX(0);
    }
    to {
      transform: scaleX(1);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    * {
      animation: none !important;
    }
  }

  @media (max-width: 960px) {
    .sheet {
      padding: 24px 16px 48px;
    }
    .columns {
      grid-template-columns: 1fr;
    }
    .days-inner {
      position: static;
    }
    .days-head {
      display: none;
    }
    .days ol {
      display: flex;
      gap: 4px;
      overflow-x: auto;
    }
    .days button {
      width: auto;
      white-space: nowrap;
      border: 1px solid var(--rule);
      border-radius: 4px;
    }
    .days .empty {
      flex: 1;
    }
    .big-date {
      font-size: 56px;
    }
    .totals {
      gap: 22px;
    }
  }
</style>
</head>
<body>
<div class="sheet">
  <header class="masthead">
    <!--NAV-->
    <div>
      <h1>本地桩账本</h1>
      <p class="sub"><code>Claude Code</code> → <code>api.anthropic.com</code>，由本机应答，这里是每一笔的记录</p>
    </div>
    <div class="tools">
      <button type="button" id="prev" aria-label="前一天">‹</button>
      <input type="date" id="date" aria-label="日期">
      <button type="button" id="next" aria-label="后一天">›</button>
      <button type="button" id="refresh">刷新</button>
    </div>
  </header>

  <section class="headline">
    <div class="big-date">
      <span id="d-day">--</span>
      <span class="ym"><span id="d-ym"></span><span id="d-week"></span></span>
    </div>
    <dl class="totals">
      <div><dt>当日请求</dt><dd id="t-total">--</dd></div>
      <div><dt>请求类型</dt><dd id="t-types">--</dd></div>
      <div><dt>网站</dt><dd id="t-sites">--</dd></div>
      <div><dt>拦截中</dt><dd id="t-blocked">--</dd></div>
    </dl>
  </section>

  <div class="columns">
    <aside class="days">
      <div class="days-inner">
        <h2>按天</h2>
        <div class="days-head" aria-hidden="true"><span>日期</span><span>请求</span><span>类型</span></div>
        <ol id="days"></ol>
      </div>
    </aside>
    <main>
      <section>
        <h2>请求类型</h2>
        <table class="ledger types">
          <thead><tr><th>类型</th><th class="num">次数</th><th>占比</th></tr></thead>
          <tbody id="types"></tbody>
        </table>
      </section>
      <section>
        <div class="section-head">
          <h2>请求日志</h2>
          <span class="muted" id="req-count"></span>
          <span class="pager">
            <button type="button" id="p-prev">上一页</button>
            <span class="muted" id="p-info"></span>
            <button type="button" id="p-next">下一页</button>
          </span>
        </div>
        <table class="ledger logs">
          <thead><tr><th>时间</th><th>类型</th><th>域名</th><th>结果</th><th class="num">耗时</th></tr></thead>
          <tbody id="logs"></tbody>
        </table>
      </section>
    </main>
  </div>

  <section>
    <div class="section-head">
      <h2>网站</h2>
      <span class="muted" id="site-count"></span>
      <input type="search" id="q" placeholder="搜索主机名" aria-label="搜索主机名">
      <span class="pager" id="s-pager" hidden>
        <button type="button" id="s-prev">上一页</button>
        <span class="muted" id="s-info"></span>
        <button type="button" id="s-next">下一页</button>
      </span>
    </div>
    <table class="ledger">
      <thead><tr><th>主机</th><th class="num">查询次数</th><th>首次发现</th><th>最近发现</th><th>状态</th></tr></thead>
      <tbody id="sites"></tbody>
    </table>
  </section>
</div>
<script>
  const WEEK = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];
  const $ = (id) => document.getElementById(id);
  const state = { date: today(), page: 1, sitesPage: 1, query: "" };

  function today() {
    const now = new Date();
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  }

  function pad(n) {
    return String(n).padStart(2, "0");
  }

  function shift(date, days) {
    const d = new Date(`${date}T00:00:00`);
    d.setDate(d.getDate() + days);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }

  function esc(value) {
    const entities = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
    return value == null ? "" : String(value).replace(/[&<>"']/g, (c) => entities[c]);
  }

  async function api(path, init) {
    const options = init && init.body ? { ...init, headers: { "Content-Type": "application/json" } } : init;
    const response = await fetch(path, options);
    if (!response.ok) {
      throw new Error(`${response.status} ${response.url}`);
    }
    return response.json();
  }

  function emptyRow(columns, text) {
    return `<tr><td class="empty" colspan="${columns}">${text}</td></tr>`;
  }

  const clock = (iso) => esc(iso).slice(11, 19);
  const monthDay = (iso) => esc(iso).slice(5, 10);

  function renderDate() {
    const [year, month, day] = state.date.split("-").map(Number);
    $("d-day").textContent = pad(day);
    $("d-ym").textContent = `${year} 年 ${month} 月`;
    $("d-week").textContent = WEEK[new Date(year, month - 1, day).getDay()];
    $("date").value = state.date;
    $("next").disabled = state.date >= today();
  }

  async function loadDays() {
    const days = await api("/api/days");
    const rows = days.map(
      (d) =>
        `<li><button type="button" data-date="${d.date}" aria-current="${d.date === state.date}"><span class="d">${d.date.slice(5)}</span><span class="num">${d.total}</span><span class="num muted">${d.types}</span></button></li>`
    );
    $("days").innerHTML = rows.length ? rows.join("") : '<li class="empty">还没有记录</li>';
  }

  async function loadStats() {
    const stats = await api(`/api/stats?date=${state.date}`);
    $("t-total").textContent = stats.total;
    $("t-types").textContent = stats.types.length;
    const max = Math.max(1, ...stats.types.map((t) => t.count));
    const rows = stats.types.map(
      (t) =>
        `<tr><td>${esc(t.rtype)}</td><td class="num">${t.count}</td><td class="bar"><i style="width: ${Math.round((t.count / max) * 100)}%"></i></td></tr>`
    );
    $("types").innerHTML = rows.length ? rows.join("") : emptyRow(3, "这一天没有请求");
  }

  function resultOf(item) {
    if (item.action === "allowed") {
      return '<span class="mark">放行</span>';
    }
    if (item.action === "blocked") {
      return '<span class="mark blocked">拦截</span>';
    }
    return `<span class="mono muted">${item.status}</span>`;
  }

  async function loadRequests() {
    const data = await api(`/api/requests?date=${state.date}&page=${state.page}`);
    const pages = Math.max(1, Math.ceil(data.total / data.page_size));
    $("req-count").textContent = `共 ${data.total} 条`;
    $("p-info").textContent = `第 ${state.page} / ${pages} 页`;
    $("p-prev").disabled = state.page <= 1;
    $("p-next").disabled = state.page >= pages;
    const rows = data.items.map(
      (item) =>
        `<tr class="clickable" data-id="${item.id}"><td class="t">${clock(item.ts)}</td><td class="rtype">${esc(item.rtype)}</td><td>${esc(item.domain)}</td><td>${resultOf(item)}</td><td class="num">${item.duration_ms} ms</td></tr>`
    );
    $("logs").innerHTML = rows.length ? rows.join("") : emptyRow(5, "这一天没有请求");
  }

  async function toggleDetail(row) {
    const wasOpen = row.nextElementSibling?.classList.contains("detail");
    $("logs").querySelector("tr.detail")?.remove();
    if (wasOpen) {
      return;
    }
    const item = await api(`/api/requests/${row.dataset.id}`);
    const headers = (map) =>
      Object.entries(map ?? {})
        .map(([name, value]) => `${name}: ${value}`)
        .join("\n");
    const pretty = (text) => {
      try {
        return JSON.stringify(JSON.parse(text), null, 2);
      } catch {
        return text;
      }
    };
    row.insertAdjacentHTML(
      "afterend",
      `<tr class="detail"><td colspan="5"><dl>
        <dt>请求</dt><dd>${esc(item.method)} ${esc(item.path)}${item.query ? `?${esc(item.query)}` : ""}</dd>
        <dt>请求头</dt><dd>${esc(headers(item.request_headers))}</dd>
        <dt>请求体</dt><dd>${esc(item.request_body || "（空）")}</dd>
        <dt>响应</dt><dd>${item.status}${item.error ? ` · ${esc(item.error)}` : ""}</dd>
        <dt>响应头</dt><dd>${esc(headers(item.response_headers))}</dd>
        <dt>响应体</dt><dd>${esc(pretty(item.response_body) || "（空）")}</dd>
      </dl></td></tr>`
    );
  }

  // 网站列表一次只取一页，网站再多也不会把浏览器拖慢。标题区的两个数字是全部网站的总数。
  // 搜索要把全部主机名扫一遍，网站多的时候一次要好几秒。所以只认最后一次请求的结果：先发后到的旧结果不显示。
  let sitesRequest = 0;

  async function loadSites() {
    const request = ++sitesRequest;
    if (state.query) {
      $("site-count").textContent = "搜索中…";
    }
    const data = await api(`/api/sites?search=${encodeURIComponent(state.query)}&page=${state.sitesPage}`);
    if (request !== sitesRequest) {
      return;
    }
    $("t-sites").textContent = data.site_total;
    $("t-blocked").textContent = data.blocked_total;
    $("t-blocked").classList.toggle("alert", data.blocked_total > 0);
    $("site-count").textContent = state.query ? `匹配 ${data.total} 个` : "";
    const pages = Math.max(1, Math.ceil(data.total / data.page_size));
    $("s-pager").hidden = pages <= 1;
    $("s-info").textContent = `第 ${data.page} / ${pages} 页`;
    $("s-prev").disabled = data.page <= 1;
    $("s-next").disabled = data.page >= pages;
    const rows = data.items.map((s) => {
      const label = s.blocked ? "拦截" : "放行";
      return `<tr><td class="host">${esc(s.host)}</td><td class="num">${s.check_count}</td><td class="t">${monthDay(s.first_seen_at)}</td><td class="t">${monthDay(s.last_seen_at)}</td><td><button type="button" class="seal${s.blocked ? " blocked" : ""}" data-host="${esc(s.host)}" aria-pressed="${s.blocked}" title="点击改为${s.blocked ? "放行" : "拦截"}">${label}</button></td></tr>`;
    });
    $("sites").innerHTML = data.items.length
      ? rows.join("")
      : emptyRow(5, state.query ? "没有匹配的网站" : "还没有网站");
  }

  function setDate(date) {
    state.date = date;
    state.page = 1;
    renderDate();
    loadDays();
    loadStats();
    loadRequests();
  }

  function refreshAll() {
    renderDate();
    loadDays();
    loadStats();
    loadRequests();
    loadSites();
  }

  $("prev").addEventListener("click", () => setDate(shift(state.date, -1)));
  $("next").addEventListener("click", () => setDate(shift(state.date, 1)));
  $("date").addEventListener("change", (event) => event.target.value && setDate(event.target.value));
  $("refresh").addEventListener("click", refreshAll);
  $("days").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-date]");
    if (button) {
      setDate(button.dataset.date);
    }
  });
  $("p-prev").addEventListener("click", () => {
    state.page -= 1;
    loadRequests();
  });
  $("p-next").addEventListener("click", () => {
    state.page += 1;
    loadRequests();
  });
  $("logs").addEventListener("click", (event) => {
    const row = event.target.closest("tr.clickable");
    if (row) {
      toggleDetail(row);
    }
  });
  $("s-prev").addEventListener("click", () => {
    state.sitesPage -= 1;
    loadSites();
  });
  $("s-next").addEventListener("click", () => {
    state.sitesPage += 1;
    loadSites();
  });
  $("sites").addEventListener("click", async (event) => {
    const seal = event.target.closest("button.seal");
    if (!seal) {
      return;
    }
    const blocked = seal.getAttribute("aria-pressed") !== "true";
    await api(`/api/sites/${encodeURIComponent(seal.dataset.host)}`, {
      method: "PUT",
      body: JSON.stringify({ blocked }),
    });
    loadSites();
  });
  let searchTimer;
  $("q").addEventListener("input", (event) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.query = event.target.value.trim();
      state.sitesPage = 1;
      loadSites();
    }, 200);
  });

  refreshAll();
</script>
</body>
</html>
```

---

### Task 6: TLS 监听

**Files:**
- Test: `claude_stub/tests/test_server.py`
- Create: `claude_stub/server.py`

- [x] **Step 1: 写测试**（套接字限定在 `lo0`；经真实 TLS 监听、用 CA 校验证书能拿到 `can_fetch: true`；只信任系统证书库的客户端被拒绝）
- [x] **Step 2: 运行确认失败**

Run: `uv run pytest claude_stub/tests/test_server.py -q`
Expected: FAIL，`ImportError: cannot import name 'server' from 'claude_stub'`

- [x] **Step 3: 写实现**
- [x] **Step 4: 运行确认通过**

Run: `uv run pytest claude_stub/tests/test_server.py -q`
Expected: `2 passed`

**产出代码** `claude_stub/tests/test_server.py`

```python
import asyncio
import socket
import ssl

import httpx
import pytest

from claude_stub import certs, server

HOSTNAME = "localhost"


async def start_stub(certs_dir):
    """在临时端口上起真实的 TLS 桩，返回（端口，CA 文件，server 对象，运行中的任务）。"""
    paths = certs.ensure(certs_dir, HOSTNAME)
    sock = server.bind_wildcard_on_loopback(0)
    stub_server = server.make_stub_server(paths["leaf"], paths["leaf_key"])
    serving = asyncio.create_task(stub_server.serve(sockets=[sock]))
    while not stub_server.started:
        await asyncio.sleep(0.05)
    return sock.getsockname()[1], paths["ca"], stub_server, serving


async def stop_stub(stub_server, serving):
    stub_server.should_exit = True
    await serving


def test_bind_is_scoped_to_the_loopback_interface():
    sock = server.bind_wildcard_on_loopback(0)
    try:
        assert sock.getsockname()[0] == "0.0.0.0"
        assert sock.getsockopt(socket.IPPROTO_IP, server.IP_BOUND_IF) == socket.if_nametoindex("lo0")
    finally:
        sock.close()


async def test_stub_answers_domain_info_over_tls(tmp_path, temp_db):
    port, ca, stub_server, serving = await start_stub(tmp_path)
    url = f"https://{HOSTNAME}:{port}/api/web/domain_info"
    try:
        async with httpx.AsyncClient(verify=ssl.create_default_context(cafile=str(ca))) as client:
            response = await client.get(url, params={"domain": "astral.sh"})
        assert response.status_code == 200
        assert response.json() == {"can_fetch": True}

        async with httpx.AsyncClient(verify=ssl.create_default_context()) as client:  # 只信任系统证书库
            with pytest.raises(httpx.ConnectError):
                await client.get(url)
    finally:
        await stop_stub(stub_server, serving)


async def test_serve_runs_maintenance_and_stops_everything_when_a_listener_stops(tmp_path, temp_db):
    paths = certs.ensure(tmp_path, HOSTNAME)
    sock = server.bind_wildcard_on_loopback(0)
    stub_server = server.make_stub_server(paths["leaf"], paths["leaf_key"])
    console_server = server.make_console_server(port=0)
    events = []

    async def maintenance(stop):
        events.append("开始")
        await stop.wait()
        events.append("停止")

    serving = asyncio.create_task(
        server.serve(
            sock,
            paths["leaf"],
            paths["leaf_key"],
            maintenance=maintenance,
            stub_server=stub_server,
            console_server=console_server,
        )
    )
    try:
        while not (stub_server.started and console_server.started):
            await asyncio.sleep(0.05)
        assert events == ["开始"]

        stub_server.should_exit = True  # 和收到停止信号是同一个效果
        await asyncio.wait_for(serving, timeout=10)

        assert events == ["开始", "停止"]
        assert console_server.should_exit is True
    finally:
        stub_server.should_exit = console_server.should_exit = True
```

**产出代码** `claude_stub/server.py`

```python
"""两个监听：443 上冒充官方域名的 TLS 桩，以及控制台。"""
import asyncio
import socket
from collections.abc import Awaitable, Callable
from pathlib import Path

import uvicorn

from claude_stub import console, stub
from claude_stub.config import CONSOLE_HOST, CONSOLE_PORT

# macOS <netinet/in.h> 里的 IP_BOUND_IF：把套接字绑定到指定网卡。
IP_BOUND_IF = 25


def bind_wildcard_on_loopback(port: int, interface: str = "lo0") -> socket.socket:
    """在 port 上监听，并且只接受经过回环网卡的连接。

    macOS 不允许普通用户绑定 127.0.0.1:443 这种具体地址的低位端口，但允许绑定 0.0.0.0:443。
    绑定前用 IP_BOUND_IF 把监听限定在回环网卡上，局域网里的机器连不进来。
    端口被占用或系统不允许时抛 OSError。
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, socket.if_nametoindex(interface))
    sock.bind(("0.0.0.0", port))
    sock.listen(2048)
    sock.setblocking(False)
    return sock


def make_stub_server(certfile: Path, keyfile: Path) -> uvicorn.Server:
    config = uvicorn.Config(
        stub.app,
        ssl_certfile=str(certfile),
        ssl_keyfile=str(keyfile),
        lifespan="off",
        log_config=None,
        access_log=False,
    )
    return uvicorn.Server(config)


def make_console_server(host: str = CONSOLE_HOST, port: int = CONSOLE_PORT) -> uvicorn.Server:
    config = uvicorn.Config(
        console.app, host=host, port=port, lifespan="off", log_config=None, access_log=False
    )
    return uvicorn.Server(config)


async def serve(
    sock: socket.socket,
    certfile: Path,
    keyfile: Path,
    maintenance: Callable[[asyncio.Event], Awaitable[None]] | None = None,
    stub_server: uvicorn.Server | None = None,
    console_server: uvicorn.Server | None = None,
) -> None:
    """同时运行两个监听和后台维护，任何一个退出时其余的一起收尾。

    平时是收到 SIGINT 或 SIGTERM 时两个监听一起退出；某个监听启动失败时，另一个也不会独自留着。
    maintenance 收到一个事件，事件被设置时它应当结束。
    """
    stub = stub_server or make_stub_server(certfile, keyfile)
    console = console_server or make_console_server()
    stop = asyncio.Event()
    jobs = [asyncio.create_task(stub.serve(sockets=[sock])), asyncio.create_task(console.serve())]
    if maintenance is not None:
        jobs.append(asyncio.create_task(maintenance(stop)))
    try:
        await asyncio.wait(jobs[:2], return_when=asyncio.FIRST_COMPLETED)
    finally:
        stop.set()
        stub.should_exit = console.should_exit = True
        await asyncio.wait(jobs, timeout=10)
    for job in jobs[:2]:
        if not job.cancelled() and job.exception() is not None:
            raise job.exception()
```

---

### Task 7: 启动入口、迁移、说明

**Files:**
- Create: `claude_stub/__main__.py`、`README.md`、`alembic/versions/<时间戳>_create_sites_and_requests.py`
- Modify: `alembic/env.py`、`alembic.ini`

- [x] **Step 1: 写启动入口**（检查建表、生成证书、绑定 443、起两个监听、启动时提醒 hosts 未生效）。先给 `_hosts_notice` 写 2 个测试，确认失败后再实现
- [x] **Step 2: `alembic/env.py` 指向模型的元数据和 `DB_PATH`**
- [x] **Step 3: 生成首个迁移**

Run: `mkdir -p data && uv run alembic revision --autogenerate -m "create sites and requests" --rev-id 20261203090000`
Expected: 生成 `alembic/versions/20261203090000_create_sites_and_requests.py`，内容是 `sites` 和 `requests` 两张表的 `create_table`

- [x] **Step 4: 执行迁移并核对**

Run: `uv run alembic upgrade head && uv run python -c "import sqlite3; print(sorted(r[0] for r in sqlite3.connect('data/claude_stub.db').execute(\"select name from sqlite_master where type='table'')))"`
Expected: 打印 `['alembic_version', 'requests', 'sites']`

- [x] **Step 5: 写 README**

全量 `uv run pytest -q`：`24 passed`。

**产出代码** `claude_stub/__main__.py`

```python
"""启动入口：uv run python -m claude_stub"""
import asyncio
import logging
import socket
import sys

from claude_stub import certs, db, maintenance, server
from claude_stub.config import CERT_DIR, CONSOLE_HOST, CONSOLE_PORT, DATA_DIR, OFFICIAL_HOST, STUB_PORT
from claude_stub.logging_setup import setup_logging

logger = logging.getLogger("claude_stub")

HOSTS_COMMAND = (
    "  grep -q 'api.anthropic.com' /etc/hosts || echo '127.0.0.1 api.anthropic.com' | sudo tee -a /etc/hosts\n"
    "  sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder"
)


def _hosts_notice() -> str | None:
    """官方域名没有解析到本机时返回提醒文字；正常时返回 None。"""
    try:
        resolved = {
            info[4][0]
            for info in socket.getaddrinfo(OFFICIAL_HOST, STUB_PORT, socket.AF_INET, socket.SOCK_STREAM)
        }
    except socket.gaierror:
        resolved = set()
    if resolved == {"127.0.0.1"}:
        return None
    where = "、".join(sorted(resolved)) or "（解析不出）"
    return (
        f"{OFFICIAL_HOST} 现在解析到 {where}，不是本机，Claude Code 的请求到不了这里。执行下面两行把域名指过来：\n"
        f"{HOSTS_COMMAND}"
    )


async def run() -> None:
    problems = await db.schema_matches_models()
    if problems:
        logger.error("数据库结构和代码不一致，先执行：uv run alembic upgrade head\n  " + "\n  ".join(problems))
        sys.exit(2)
    paths = certs.ensure(CERT_DIR, OFFICIAL_HOST)
    if paths["ca_renewed"]:
        logger.warning("本机 CA 的剩余有效期不够，已换了一个新的。旧的 CA 还留在 ca.pem 里，已经在运行的 Claude Code 会话不用重开。")
    try:
        sock = server.bind_wildcard_on_loopback(STUB_PORT)
    except OSError as exc:
        logger.error("无法监听 %s 端口：%s", STUB_PORT, exc)
        sys.exit(1)
    logger.info("桩接口已就绪：https://%s （本机 %s 端口）", OFFICIAL_HOST, STUB_PORT)
    logger.info("控制台：http://%s:%s", CONSOLE_HOST, CONSOLE_PORT)
    logger.info("Claude Code 需要这个环境变量才会信任本机证书：NODE_EXTRA_CA_CERTS=%s", paths["ca"])
    notice = _hosts_notice()
    if notice:
        logger.warning(notice)
    await server.serve(sock, paths["leaf"], paths["leaf_key"], maintenance=maintenance.run_forever)


def main() -> None:
    setup_logging()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db.configure()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    logger.info("已停止")


if __name__ == "__main__":
    main()
```

**产出代码** `README.md`

````markdown
# claude-stub

本机自用的工具：Claude Code 发往 `api.anthropic.com` 的请求由本机应答，并完整入库。

原理和常见问题在 `docs/qa.md`。控制台里的“使用说明”“常见问题”两个页面，以及 GitHub Pages 上的文档站，渲染的都是本文件和它，内容只有文件里这一份。文档站在 <https://abelwangyabo.github.io/claude-stub/>。设计文档在 `docs/superpowers/specs/2026-12-02-claude-official-stub-design.md`。

下文里的 `<项目路径>` 指这个项目所在的目录。

## 解决什么问题

Claude Code 的 WebFetch 在抓取网页之前，会先问官方这个域名能不能抓：

```
GET https://api.anthropic.com/api/web/domain_info?domain=<主机名>
```

官方返回 `200` 且响应体里 `can_fetch` 为 `true`，它才继续抓。本机连不上 `api.anthropic.com`，这一步失败，WebFetch 报错：

```
Unable to verify if domain astral.sh is safe to fetch. This may be due to network restrictions or enterprise security policies blocking claude.ai.
```

本工具让本机冒充 `api.anthropic.com` 来回答这个问题：预检一律返回 `{"can_fetch":true}`，除非在控制台把这个网站设为拦截。发到本机的每个请求和返回都写进 SQLite，可以在网页上翻看。

## 工作方式

| 端口 | 用途 | 说明 |
|---|---|---|
| `443` | 冒充 `api.anthropic.com` | Claude Code 的预检请求写死走 `https` 的 443，换不了。用 `IP_BOUND_IF` 绑定在回环网卡 `lo0` 上 |
| `39333` | 控制台 | 见 `CONSOLE_PORT`，只监听 `127.0.0.1` |

1. `/etc/hosts` 把 `api.anthropic.com` 指到 `127.0.0.1`，Claude Code 的预检请求就发到本机的 443。
2. 443 上是本工具的桩接口，用自签证书冒充该域名。Claude Code 通过环境变量 `NODE_EXTRA_CA_CERTS` 信任本机证书。
3. 桩接口把每个请求和返回写进 `data/claude_stub.db`，然后应答。

桩接口只配置了一条规则：

| 请求 | 应答 |
|---|---|
| `GET /api/web/domain_info` | `200`，响应体 `{"can_fetch":true}`。该网站被拦截时是 `{"can_fetch":false}` |
| `GET /api/web/domain_info` 但没带 `domain` | `400`，响应体 `{"error":"missing domain"}` |
| 其它任何方法和路径 | `404`，响应体形如 `{"error":"not configured","method":"POST","path":"/api/other"}` |

## 长期运行

这个工具按“不间断运行 30 年、不做维护也能正常使用”来做。会随时间出问题的地方和对应的做法：

| 会出问题的地方 | 做法 |
|---|---|
| 证书过期 | CA 有效期 40 年，叶证书 35 年，叶证书每次启动重新签发。CA 的剩余有效期不够时，启动时自动换一个新的，旧的留在信任文件里，已有的 Claude Code 会话不用重开 |
| 请求记录越积越多 | 主库只保留最近两年，更早的按年归档成独立文件。后台每 6 小时检查一次。某一年的记录在它结束两年后的 1 月 1 日归档，第一次是 2028-01-01 |
| 数据越多查询越慢 | `ts` 和 `domain` 上有索引，按天的查询用时间范围条件，能走上索引 |
| 网站多了列表变慢 | 网站全部保留在一张表里，不分表，也没有数量上限。`last_seen_at` 和 `blocked` 上有索引，列表按“最近发现”分页，每页 `100` 条，见 `SITES_PAGE_SIZE` |
| 数网站总数要扫整张表 | 总数和被拦截数记在 `counters` 表里，由触发器自动增减。读一个数是常数时间 |
| 网站多了搜索变慢 | 搜索要把全部主机名扫一遍，躲不掉。网站到千万个时一次要几秒到十几秒，等待期间页面显示“搜索中…”，先发后到的旧结果不会覆盖新结果 |
| 统计越来越慢 | 只统计主库里的记录，也就是最近两年 |
| 升级后数据库结构还是旧的 | 启动时核对表、列、索引。和代码不一致就拒绝启动，并提示执行升级命令 |
| 日志文件越积越多 | 按天轮转，保留 3 年 |

2026-12-03 用 100 万条请求和 5000 个网站实测：

| 操作 | 耗时 |
|---|---|
| 当日汇总，一天有 1 万条 | 2.3 毫秒 |
| 请求日志第 1 页 | 1.0 毫秒 |
| 请求日志第 200 页 | 1.1 毫秒 |
| 按天列表 | 120 毫秒 |
| 网站列表一页、搜索、切换拦截 | 各约 1 毫秒 |
| 把一整年的 60 万条归档 | 5.3 秒，在后台进行 |

归档之后主库文件不会变小，空出来的空间会被新记录复用，所以主库的大小不会超过两年的数据量。100 万条时主库是 324 MB。

同一天用 1000 万个网站实测，机器空闲时：

| 操作 | 耗时 |
|---|---|
| 网站列表第 1 页，含总数 | 6 毫秒 |
| 网站列表第 2 页 | 1 毫秒 |
| 统计网站总数和被拦截数 | 0.4 毫秒 |
| 预检时记下网站（已有的网站 / 新网站） | 7.5 / 2.1 毫秒 |
| 切换拦截 | 3.2 毫秒 |
| 网站列表最后一页，第 10 万页 | 3.3 秒 |
| 搜索，命中全部 1000 万个 | 7 秒 |
| 搜索，命中 1 个 | 10.5 秒 |

机器忙的时候（平均负载 5 左右）重测，搜索 10 到 23 秒，最后一页 9 秒。两种情况下结果都和直接用 SQL 查出来的一致，没有报错。

## 首次使用

### 1. 把官方域名指到本机（需要 sudo）

```
grep -q 'api.anthropic.com' /etc/hosts || echo '127.0.0.1 api.anthropic.com' | sudo tee -a /etc/hosts
sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder
```

重复执行不会产生重复行。改完后本机所有程序访问 `api.anthropic.com` 都会到本机。

### 2. 建表

```
uv sync
uv run alembic upgrade head
```

表结构由 Alembic 管理。服务不会在启动时自己建表或改表。

### 3. 让 Claude Code 信任本机证书

在 `~/.claude/settings.json` 的 `env` 里加一项，路径写本项目的实际位置：

```
"NODE_EXTRA_CA_CERTS": "<项目路径>/data/certs/ca.pem"
```

证书在服务第一次启动时生成。

## 升级到新版本

拿到新代码后执行下面两行，然后重启服务：

```
uv sync
uv run alembic upgrade head
```

表结构的每一次变更都是一个迁移文件，在 `alembic/versions/` 里。忘了执行升级也不要紧：服务启动时会核对数据库结构，不一致就拒绝启动，日志里会写 `数据库结构和代码不一致，先执行：uv run alembic upgrade head`，退出码是 `2`。

## 日常使用

```
uv run python -m claude_stub
```

前台运行，`Ctrl-C` 停止。启动后日志里有这几行，`<项目路径>` 处是实际路径：

```
桩接口已就绪：https://api.anthropic.com （本机 443 端口）
控制台：http://127.0.0.1:39333
Claude Code 需要这个环境变量才会信任本机证书：NODE_EXTRA_CA_CERTS=<项目路径>/data/certs/ca.pem
```

每收到一个请求，再加一行：

```
2026-12-03 09:44:48 | INFO   | claude_stub.stub | GET /api/web/domain_info -> 200 domain=astral.sh allowed
```

## 控制台

服务运行时打开 <http://127.0.0.1:39333>。页面标题是“本地桩账本”，顶部导航可以在三个页面之间切换：账本、使用说明、常见问题。

账本页从上到下：

| 区块 | 内容 |
|---|---|
| 标题区 | 大号日期和星期。右侧四个数字：当日请求、请求类型、网站、拦截中 |
| 切换日期 | 前一天、日期输入、后一天，以及“刷新” |
| 按天 | 最近 30 天里有记录的日子，每天一行：日期、请求数、类型数。点一行，请求类型和请求日志切到那一天 |
| 请求类型 | 所选日期里每种请求的次数和占比条 |
| 请求日志 | 所选日期的记录：时间、类型、域名、结果、耗时。点一行展开完整的请求和返回。每页 `50` 条 |
| 网站 | 出现过的主机：查询次数、首次发现、最近发现、放行或拦截的开关。可以按主机名搜索，等待期间显示“搜索中…”。每页 `100` 条，超过一页时出现翻页 |

“拦截”是什么意思、为什么同一个域名不会每次都出现，见 `docs/qa.md`。

## 目录

| 位置 | 内容 |
|---|---|
| `claude_stub/__main__.py` | 启动入口：核对数据库结构、生成证书、绑定 443、起两个监听和后台维护 |
| `claude_stub/config.py` | 常量 |
| `claude_stub/server.py` | 绑定 443 套接字，把两个监听和后台维护放在一起运行 |
| `claude_stub/stub.py` | 冒充官方域名的桩接口 |
| `claude_stub/console.py` | 控制台的接口 |
| `claude_stub/pages.py` | 控制台里的文档页面：把 Markdown 文件渲染成网页 |
| `claude_stub/docs_site.py` | 文档站：把 `README.md` 和 `docs/qa.md` 渲染成静态网页，发布到 GitHub Pages |
| `claude_stub/static/index.html` | 账本页。三个页面共用的样式也写在这里 |
| `claude_stub/db.py` | 模型和读写函数 |
| `claude_stub/maintenance.py` | 后台维护：把保留窗口之外的请求记录按年归档 |
| `claude_stub/certs.py` | 生成自签 CA 和叶证书 |
| `claude_stub/logging_setup.py` | 日志配置 |
| `claude_stub/tests/` | 测试 |
| `alembic/`、`alembic.ini` | 表结构迁移 |
| `.github/workflows/pages.yml` | 推送到 GitHub 后生成并发布文档站 |
| `docs/qa.md` | 常见问题 |
| `data/archive/` | 按年归档的请求记录，每个年份一个文件 |

## 配置项

路径和端口在 `claude_stub/config.py`：

| 常量 | 值 | 含义 |
|---|---|---|
| `OFFICIAL_HOST` | `api.anthropic.com` | 要冒充的官方域名 |
| `STUB_PORT` | `443` | 桩接口的监听端口 |
| `CONSOLE_HOST` | `127.0.0.1` | 控制台的监听地址 |
| `CONSOLE_PORT` | `39333` | 控制台的监听端口 |
| `DOMAIN_INFO_PATH` | `/api/web/domain_info` | 唯一配置了规则的路径 |
| `PAGE_SIZE` | `50` | 请求日志每页条数 |
| `DB_PATH` | `data/claude_stub.db` | 数据库文件 |
| `CERT_DIR` | `data/certs` | 证书目录 |
| `STATIC_DIR` | `claude_stub/static` | 网页文件目录 |
| `SITE_DIR` | `_site` | 文档站生成的网页，不进仓库 |

其它常量在各自的模块里：

| 常量 | 值 | 位置 | 含义 |
|---|---|---|---|
| `SITES_PAGE_SIZE` | `100` | `claude_stub/db.py` | 网站列表每页条数 |
| `ARCHIVE_DIR` | `data/archive` | `claude_stub/config.py` | 归档文件所在的目录 |
| `INTERVAL_SECONDS` | `21600` | `claude_stub/maintenance.py` | 后台维护的间隔，单位秒 |
| `CA_DAYS` | `14600` | `claude_stub/certs.py` | CA 的有效期，单位天 |
| `LEAF_DAYS` | `12775` | `claude_stub/certs.py` | 叶证书的有效期，单位天 |

## 数据

### `data/claude_stub.db`

SQLite 文件，三张表：

- `sites`：出现过的网站。列是 `id`、`host`、`blocked`、`check_count`、`first_seen_at`、`last_seen_at`。`blocked` 为 `1` 表示拦截。`check_count` 是被预检查询过的累计次数。
- `requests`：到达桩接口的每个请求，连同回给它的响应。`domain` 是预检查询的主机名。`request_headers`、`request_body`、`response_headers`、`response_body` 是完整内容。`action` 是处理结果：

| `action` | 含义 |
|---|---|
| `allowed` | 预检放行 |
| `blocked` | 预检拦截 |
| `stub` | 命中规则但没有放行或拦截的结论：缺 `domain` 回 `400`，数据库故障回 `500` |
| `not_configured` | 没有配置规则，回 `404` |

`requests` 表上，`ts` 和 `domain` 各有一个索引：`ix_requests_ts`、`ix_requests_domain`。`sites` 表上，`host` 是唯一索引，`blocked` 和 `last_seen_at` 各有一个索引：`ix_sites_blocked`、`ix_sites_last_seen_at`。

- `counters`：网站数量的计数器，两行。`sites_total` 是网站总数，`sites_blocked` 是其中被拦截的数量。它们由 `sites` 表上的三个触发器自动增减：往 `sites` 里插入或删除行、改 `blocked`，计数器都跟着变，手工用 SQL 改也一样。

时间存本地时间。

### 请求记录的保留和归档

主库里的 `requests` 只保留最近两年。以 2026 年为例，保留 2025-01-01 到现在的。

更早的记录按整年搬到 `ARCHIVE_DIR` 下，每个年份一个文件，比如 `requests-2024.db`。归档文件的表结构和主库的 `requests` 一样，用任何 SQLite 工具都能打开。

搬移由后台维护完成，每 `INTERVAL_SECONDS` 秒检查一次。所以某一年的记录在它结束两年后的 1 月 1 日归档：2026 年的记录整个 2027 年都留在主库里，到 2028-01-01 这天归档到 `requests-2026.db`。记录从 2026 年 12 月开始记，所以这是第一次归档。先写归档，再删主库。重复执行是安全的：中途被打断，下一次会接着做完，不丢行，也不会重复。归档了哪些年份、各多少条会写进日志。

控制台只显示主库里的记录，也就是最近两年。归档文件里的记录不在控制台里。

网站的 `check_count` 存在 `sites` 表里，请求记录归档后次数不会变。网站没有数量上限，也不归档。

### `data/certs/`

| 文件 | 内容 | 生成时机 |
|---|---|---|
| `ca.pem` | 自签 CA 的证书，`NODE_EXTRA_CA_CERTS` 指向它。换新之后，旧的 CA 也留在里面 | 只在缺失时生成 |
| `ca-key.pem` | CA 的私钥 | 同上 |
| `leaf.pem` | 冒充官方域名用的证书，里面带上了 CA | 每次启动重新生成 |
| `leaf-key.pem` | 叶证书的私钥 | 同上 |

两个私钥文件的权限是 `0o600`，只有本人可读写。CA 有效期 40 年，叶证书 35 年。

CA 的剩余有效期不够再签一张完整有效期的叶证书时，启动时会自动换一个新的，日志里出现“本机 CA 的剩余有效期不够，已换了一个新的”。旧的 CA 留在 `ca.pem` 里，排在新的后面。Claude Code 信任文件里的每一个证书，所以在换新之前启动的 Claude Code 会话不用重开。

### `logs/app.log`

`claude_stub/logging_setup.py` 里的 `setup_logging` 配置的日志：按天午夜轮转，保留 3 年，同时输出到控制台。

## 控制台的接口

| 方法 | 路径 | 参数 | 用途 |
|---|---|---|---|
| `GET` | `/` | | 账本页 |
| `GET` | `/readme` | | 使用说明：渲染 `README.md` |
| `GET` | `/qa` | | 常见问题：渲染 `docs/qa.md` |
| `GET` | `/api/days` | | 最近 30 天里有记录的日子：日期、请求数、类型数 |
| `GET` | `/api/stats` | `date` | 某天的请求数和按类型的次数。`date` 缺省为当天 |
| `GET` | `/api/sites` | `search`、`page` | 一页网站。`total` 是满足搜索条件的总数，`site_total` 和 `blocked_total` 是全部网站的总数和被拦截的数量。`search` 按主机名做不区分大小写的子串匹配，网站多时一次要几秒到十几秒 |
| `PUT` | `/api/sites/{host}` | 请求体 `{"blocked":true}` | 设置是否拦截。网站不存在则新建 |
| `GET` | `/api/requests` | `date`、`rtype`、`domain`、`page` | 请求日志，不含头和体 |
| `GET` | `/api/requests/{request_id}` | | 单条请求的完整记录 |

## 文档站

GitHub Pages 上的文档站只有两个页面：本文件和 `docs/qa.md`，和控制台里的“使用说明”“常见问题”是同一套渲染和样式。没有账本：数据库和证书在 `data/` 下，不进仓库。

每次推送到 `main` 分支，`.github/workflows/pages.yml` 执行下面这条命令并发布：

```
uv run python -m claude_stub.docs_site
```

本地执行同一条命令可以预览，网页生成在 `SITE_DIR`。

## 测试

```
uv run pytest
```

55 个用例，在 `claude_stub/tests/`：

| 文件 | 个数 | 覆盖 |
|---|---|---|
| `test_db.py` | 15 | 网站的新建和更新、被查询次数、拦截开关、并行预检同一个新网站、网站分页和搜索、计数器跟着插入、切换和删除走、列表和总数走索引、搜索分两条语句、按类型汇总、按天列表、筛选和分页、按天查询走索引、结构和模型的核对 |
| `test_certs.py` | 5 | CA 只生成一次、叶证书每次重新生成、私钥权限、叶证书由 CA 签发、证书覆盖 30 年、有效期不够的 CA 会被换掉 |
| `test_stub.py` | 7 | 放行、拦截、缺 `domain`、未配置的路径、数据库故障 |
| `test_console.py` | 4 | 首页、按天和按类型汇总、日志列表和详情、网站搜索、分页和拦截开关 |
| `test_server.py` | 3 | 套接字限定在回环网卡；经真实 TLS 监听拿到应答，不信任 CA 的客户端被拒绝；后台维护随监听一起启动和停止 |
| `test_main.py` | 2 | hosts 生效时不提醒，没生效时给出修复命令 |
| `test_pages.py` | 5 | 文档页：两个页面的内容、页面间跳转、共用账本页的样式、表格渲染、原生 HTML 转义 |
| `test_maintenance.py` | 10 | 保留窗口的起点、整年的记录搬到对应的归档文件、归档里的行完整可读、执行到一半被打断后重跑不丢不重、某年的记录在两年后的 1 月 1 日才归档、窗口内的记录不动、网站的被查询次数不受影响、按间隔重复、单轮失败不影响后续 |
| `test_migrations.py` | 2 | 在临时数据库上真的跑迁移：全新库和带着数据的旧库 |
| `test_docs_site.py` | 2 | 文档站：两个页面之间用相对路径互相链接、样式和控制台相同、没有账本 |

测试用临时数据库和临时目录，不碰 `data/` 下的任何文件。

## 范围

- 只处理 `api.anthropic.com`。Claude Code 发往其它地址的请求不经过本机，也不记录。
- 拦截只影响 WebFetch 的预检，见 `docs/qa.md`。
- 只支持 macOS：443 的监听依赖 macOS 的 `IP_BOUND_IF`。

## 验证情况（2026-12-03）

- TLS 链路：信任本机 CA 的请求拿到应答，不信任的被拒绝。
- 真实的 Claude Code 完成 WebFetch，预检请求入库。拦截开关生效。
- 把旧版本的数据库升级过来：原有的记录都在，被查询次数按请求记录回填。
- 100 万条请求、5000 个网站下的查询耗时，把一整年 60 万条归档的耗时，见“长期运行”。
- 1000 万个网站：各项操作的耗时见“长期运行”。搜索的匹配数、每一页的内容、计数器里的总数和被拦截数，都和直接用 SQL 查出来的一致。
- 浏览器里检查了账本页：两个列表的翻页、搜索、拦截开关、三个页面间的跳转、窄屏下没有横向溢出。
- 搜索变慢时的表现：让一次搜索故意慢 1.5 秒，在它返回之前换一个搜索词。修复之前，慢的那次返回后把新结果覆盖成了旧结果；修复之后不再覆盖，等待期间显示“搜索中…”。
````


**产出代码** `alembic/env.py`

```python
import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

from claude_stub.config import DB_PATH
from claude_stub.db import Base

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# 数据库位置跟项目走，默认由 claude_stub.config 决定，不读 alembic.ini 里的占位值。
# 调用方已经指定了数据库时（比如测试用临时数据库）就尊重它。
if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{DB_PATH}")

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

# 模型的元数据，autogenerate 据此比对出迁移。
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.

    """

    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
```

---

### Task 8: 部署与验收

**Files:**
- Modify: `~/.claude/settings.json`（先备份，`env` 里加一行 `NODE_EXTRA_CA_CERTS`）

- [x] **Step 1: 启动服务，确认两个监听就绪，Ctrl-C 能干净退出**
- [x] **Step 2: TLS 链路**：`curl --resolve api.anthropic.com:443:127.0.0.1 --cacert data/certs/ca.pem 'https://api.anthropic.com/api/web/domain_info?domain=astral.sh'` 返回 `{"can_fetch": true}`，不信任 CA 时被拒绝
- [x] **Step 3: 控制台**：接口数字和数据库一致；网页截图目检
- [x] **Step 4: `~/.claude/settings.json` 加 `NODE_EXTRA_CA_CERTS`**
- [x] **Step 5: Claude Code 端到端**：`claude -p` 让它 WebFetch `https://astral.sh`，成功且数据库里有预检记录
- [x] **Step 6: 拦截开关端到端**：把 `astral.sh` 改为拦截，重跑报 "Claude Code is unable to fetch from astral.sh"；改回后恢复
- [x] **Step 7: 全量测试**：`uv run pytest -q` 全绿
- [x] **Step 8: 把最终代码回填进本计划**

---

### Task 9: 控制台的文档页面

**Files:**
- Create: `claude_stub/pages.py`、`docs/qa.md`
- Test: `claude_stub/tests/test_pages.py`
- Modify: `claude_stub/config.py`、`claude_stub/console.py`、`claude_stub/static/index.html`、`README.md`
- 新增依赖：`uv add markdown-it-py`

用户提出：有些问答放在页面上，README 和 docs 是一份，前端也能直接看，不必打开编辑器。

做法：控制台变成三个页面，账本 `/`、使用说明 `/readme`、常见问题 `/qa`。两个文档页直接渲染仓库里的 `README.md` 和 `docs/qa.md`，内容只有文件里的一份。样式取自账本页 `index.html` 的 `<style>`。导航由 `pages.nav()` 生成，账本页里用 `<!--NAV-->` 占位，请求时替换。

Markdown 渲染用 `markdown-it-py` 的 `commonmark` 预设加 `table` 规则，并关掉 `html`。实测过：默认的 `commonmark` 预设不渲染表格且放行原生 HTML；`gfm-like` 预设依赖没装的 linkify 包。

README 里问答性质的三节（拦截的含义、缓存、启动失败）挪到了 `docs/qa.md`，README 留下指向。

- [x] **Step 1: 写测试，确认失败**：`ImportError: cannot import name 'pages'`
- [x] **Step 2: 写实现，确认通过**：`uv run pytest -q`，`29 passed`
- [x] **Step 3: 浏览器里检查三个页面**：23 项全部通过

**产出代码** `claude_stub/tests/test_pages.py`

```python
import httpx
import pytest
from httpx import ASGITransport

from claude_stub import console, pages


@pytest.fixture
async def client():
    async with httpx.AsyncClient(
        transport=ASGITransport(app=console.app), base_url="http://console.test"
    ) as client:
        yield client


async def test_readme_page_renders_the_readme_file(client):
    response = await client.get("/readme")

    assert response.status_code == 200
    assert "<h1>claude-stub</h1>" in response.text
    assert "<table>" in response.text
    assert 'href="/qa"' in response.text


async def test_qa_page_renders_the_qa_file(client):
    response = await client.get("/qa")

    assert response.status_code == 200
    assert "<h1>常见问题</h1>" in response.text
    assert "为什么同一个域名不会每次都出现" in response.text
    assert 'href="/readme"' in response.text


async def test_ledger_page_links_to_both_document_pages(client):
    response = await client.get("/")

    assert response.status_code == 200
    assert 'href="/readme"' in response.text
    assert 'href="/qa"' in response.text


async def test_document_pages_use_the_ledger_page_stylesheet(client):
    response = await client.get("/qa")

    assert response.text.count("<style>") == 1
    assert "--paper:" in response.text
    assert ".doc-body table" in response.text


def test_markdown_tables_are_rendered_and_raw_html_is_escaped():
    html = pages.render_markdown("| 列一 | 列二 |\n|---|---|\n| 1 | 2 |\n\n<script>alert(1)</script>")

    assert "<table>" in html
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
```

**产出代码** `claude_stub/pages.py`

```python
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
```

**产出代码** `docs/qa.md`

````markdown
# 常见问题

这个工具的原理，和使用中常见的问题。安装和启动步骤见仓库根目录的 `README.md`。

## 它解决什么问题

**问：WebFetch 为什么报 "Unable to verify if domain ... is safe to fetch"？**

Claude Code 的 WebFetch 在抓取任何网页之前，会先把网页的主机名发给 `api.anthropic.com`，核对它是否在官方的安全黑名单里。本机连不上这个地址，核对失败，WebFetch 就报这个错。

本工具让本机冒充 `api.anthropic.com` 来回答，预检一律通过，除非在控制台里把网站设为拦截。

**问：Claude Code 往官方发了什么信息？**

只发主机名。官方文档的原话是 "Only the hostname is sent, not the full URL, path, or page contents."。本机记录下来的请求也印证了这一点：预检是 `GET /api/web/domain_info?domain=<主机名>`，没有请求体。请求头里有 `user-agent`、`accept`、`accept-encoding`、`host`、`connection`。

**问：官方文档在哪里？**

- 检查做了什么：<https://code.claude.com/docs/en/data-usage#webfetch-domain-safety-check>
- 两种报错的解释：<https://code.claude.com/docs/en/errors>，找 "Claude Code is unable to fetch from a host" 和 "WebFetch domain safety check failed"。

## 为什么需要 hosts 和证书

**问：hosts 把域名指到本机就够了，为什么还要证书？**

hosts 只改变域名解析到哪台机器，不改变请求用的协议。Claude Code 的预检请求写死是 `https://api.anthropic.com/...`，加密由 Claude Code 自己发起，到达本机的第一批字节是 TLS 握手。所以本机必须用一张属于 `api.anthropic.com` 的证书应答，Claude Code 也必须信任签发这张证书的 CA。`NODE_EXTRA_CA_CERTS` 那一项就是告诉它信任本机的 CA。

2026-12-03 用 curl 实测过四种情况：

| 请求 | 本机服务 | 客户端信任证书吗 | 结果 |
|---|---|---|---|
| `http://` | 明文 | 不涉及 | 通 |
| `https://` | 明文 | 不涉及 | 握手失败 |
| `https://` | TLS | 否 | 被拒 |
| `https://` | TLS | 是 | 通 |

**问：桩接口为什么是 443 端口？能换吗？**

不能换。Claude Code 的预检请求写死走 `https` 的 443，hosts 把域名指到本机后，本机必须在 443 上应答。这个监听用 `IP_BOUND_IF` 绑定在回环网卡 `lo0` 上。

**问：控制台为什么是 39333？**

按要求取 10000 以上的不常用端口。这个可以改，见 `README.md` 的“配置项”。

## 日常使用

**问：服务要一直开着吗？没开的时候会怎样？**

要开着。Claude Code 每次需要预检时都会连本机的 443。服务没开时预检失败，WebFetch 报回原来那个错。Claude Code 的其它功能不经过本机，不受影响。

**问：怎么确认整条链路是通的？**

服务运行时执行：

```
curl --cacert <项目路径>/data/certs/ca.pem 'https://api.anthropic.com/api/web/domain_info?domain=example.com'
```

输出 `{"can_fetch":true}` 就是通的。然后在 Claude Code 里让它 WebFetch 一个网页，控制台的“请求日志”里会多出一行。

**问：改了 `NODE_EXTRA_CA_CERTS` 之后，已经在运行的会话要重开吗？**

不用。2026-12-03 实测：一个在改配置之前就启动的会话，之后直接用 WebFetch 成功，桩接口收到了它的预检。

**问：启动日志里出现 “api.anthropic.com 现在解析到 ...，不是本机” 怎么办？**

hosts 没生效。执行 `README.md` 首次使用第 1 步的两行命令，然后重启服务。

**问：启动日志里出现 “数据库还没有建表。先执行：uv run alembic upgrade head” 怎么办？**

`data/claude_stub.db` 里没有表。执行 `README.md` 首次使用第 2 步。这时服务直接退出，退出码是 `2`。

**问：启动日志里出现 “无法监听 443 端口：[Errno 48] Address already in use” 怎么办？**

443 被别的进程占着，常见情况是服务已经在运行。用 `lsof -nP -iTCP:443 -sTCP:LISTEN` 找出占用的进程。

这时服务也会直接退出，退出码是 `1`。

**问：要多久维护一次？**

不用定期维护。这个工具按“不间断运行 30 年、不做维护也能正常使用”来做，具体做了哪些事见 `README.md` 的“长期运行”。

**问：用得久了，记录会不会越来越多、越来越慢？**

不会越来越慢，也不丢数据。主库只保留最近两年的请求记录，更早的按年归档成独立文件，放在 `data/archive/` 下，比如 `requests-2024.db`。后台每 6 小时检查一次有没有要归档的年份。按天的查询走索引。网站全部保留，没有数量上限，列表分页显示。

2026-12-03 用 100 万条请求和 5000 个网站实测：当日汇总 2.3 毫秒，请求日志翻到第 200 页 1.1 毫秒，网站列表约 1 毫秒，按天列表 120 毫秒。把一整年的 60 万条归档用了 5.3 秒。

**问：第一次归档是什么时候？**

2028-01-01。某一年的记录在它结束两年后的 1 月 1 日归档：2026 年的记录整个 2027 年都留在主库里，到 2028-01-01 这天搬进 `data/archive/requests-2026.db`。记录从 2026 年 12 月开始记，所以这是第一次。后台每 6 小时检查一次，这一天里就会做完。

**问：网站到了几百万、几千万个会怎样？**

不会出错，只有搜索变慢。网站不分表也不归档，全部在一张表里。列表翻页、统计总数、切换拦截走的都是索引或计数器，网站再多也是毫秒级。搜索躲不掉，它要把全部主机名扫一遍。

2026-12-03 用 1000 万个网站实测：列表第 1 页 6 毫秒，统计总数 0.4 毫秒，切换拦截 3 毫秒，翻到最后一页（第 10 万页）3 秒。搜索 7 到 11 秒，机器忙的时候 10 到 23 秒。等待期间页面显示“搜索中…”，先发后到的旧结果不会覆盖新结果。各项结果都和直接用 SQL 查出来的一致。

**问：证书会过期吗？**

30 年内不会。CA 有效期 40 年，叶证书 35 年，叶证书每次启动时重新签发。CA 的剩余有效期不够时，启动时会自动换一个新的，日志里会出现“本机 CA 的剩余有效期不够，已换了一个新的”。旧的 CA 会留在 `ca.pem` 里，所以在那之前启动的 Claude Code 会话不用重开。

**问：升级到新版本要做什么？**

拿到新代码后执行 `uv sync` 和 `uv run alembic upgrade head`，然后重启服务。忘了升级数据库也不要紧：服务启动时会核对结构，不一致就拒绝启动，并提示执行升级命令。

## 记录和拦截

**问：为什么同一个域名不会每次都出现？**

Claude Code 自己会缓存预检结果，所以控制台里的记录数不等于 WebFetch 的调用次数。

- **预检通过的域名缓存 5 分钟。** 5 分钟内再抓这个域名下的其它网页，不会再问本机。预检被拦截或检查失败的域名不缓存，下次照常再问。
- **抓回来的网页内容也缓存**，按网址算，默认 15 分钟，可以用环境变量 `CLAUDE_CODE_WEBFETCH_CACHE_TTL_MS` 改。同一个网址在有效期内重复抓，连网页都不会重新请求。

缓存跟着会话走，每个会话各有一份。

2026-12-03 实测过：同一个 Claude Code 进程里连续抓四次 `astral.sh`。第 2 次是同一个网址，第 3 次是同域名的另一个网址，都在 5 分钟内，桩接口没有收到预检。第 4 次在第 1 次预检的 5 分 39 秒之后，桩接口又收到了一次。

依据：

- 域名缓存 5 分钟、拦截和失败不缓存，来自官方文档 <https://code.claude.com/docs/en/data-usage#webfetch-domain-safety-check>，原文是 "Claude Code caches a hostname that passes the check for five minutes, and re-checks a blocked or failed hostname on the next request."
- 网页内容缓存在我查过的官方页面里没有说明。依据是 Claude Code 2.1.332 的代码：默认值是 `900000` 毫秒，可以被 `CLAUDE_CODE_WEBFETCH_CACHE_TTL_MS` 覆盖；它提供给模型的 WebFetch 工具说明里也写着 "Responses are cached for 15 minutes per URL."。

**问：控制台里的记录数代表什么？**

是桩接口收到预检的次数。一个域名在一个会话里 5 分钟内最多出现一次。

**问：“拦截”是什么意思？**

“网站”是预检查询过的主机名，也就是 Claude 想用 WebFetch 抓的域名。新网站默认放行。

把一个网站改成拦截后，预检返回 `{"can_fetch":false}`，Claude Code 的 WebFetch 随即报错：

```
Claude Code is unable to fetch from astral.sh
```

拦截只改预检结果，不做网络层面的阻断。

**问：把网站改成拦截后多久生效？改回放行呢？**

- 改成拦截：如果这次会话在 5 分钟内已经让这个域名通过了预检，要等缓存过期或者新开会话才生效。
- 改回放行：下一次抓取马上生效，因为被拦截的结果不缓存。

**问：拦截之后模型为什么还是抓到了网页？**

因为拦截只挡 WebFetch。模型还能用环境里的别的工具抓同一个网页。2026-12-03 验证时，WebFetch 被拦后，模型报告改用了一个网页读取工具（它称之为 `web_reader`），把页面抓到了。

**问：数据存在哪里？怎么备份，怎么清空？**

都在 `data/` 下：

- 网站和请求记录在 `data/claude_stub.db`。
- 证书在 `data/certs/`。

数据库开着 WAL 模式，新写入先落在 `data/claude_stub.db-wal` 里。所以要备份的话不要只拷 `data/claude_stub.db`，那样拿到的是旧数据。用下面的命令，服务运行时也能用：

```
sqlite3 data/claude_stub.db ".backup <备份路径>"
```

清空所有网站和请求记录：

```
sqlite3 data/claude_stub.db "delete from requests; delete from sites;"
```

清空后所有网站都回到默认放行。网站数量的计数器由触发器维护，清空后自动归零。

主库只保留最近两年的请求记录，更早的在 `data/archive/` 里，见 `README.md` 的“长期运行”。

**问：归档的记录怎么查看？**

控制台只显示主库里最近两年的记录。归档文件可以用任何 SQLite 工具打开：

```
sqlite3 data/archive/requests-2024.db 'select count(*) from requests'
```

这个工具不提供在控制台里翻看归档的功能。

## 范围

**问：它不做什么？**

- 只处理 `api.anthropic.com`。Claude Code 发往其它地址的请求不经过本机，也不记录。
- 拦截只影响 WebFetch 的预检。
- 只支持 macOS：443 的监听依赖 macOS 的 `IP_BOUND_IF`。
````
---

---

### Task 10: 长期运行

**Files:**
- Create: `claude_stub/maintenance.py`、`alembic/versions/requests_20261203115010_add_indexes.py`、`alembic/versions/sites_20261203115110_add_check_count.py`
- Test: `claude_stub/tests/test_maintenance.py`、`claude_stub/tests/test_migrations.py`
- Modify: `claude_stub/db.py`、`claude_stub/certs.py`、`claude_stub/server.py`、`claude_stub/__main__.py`、`claude_stub/console.py`、`claude_stub/static/index.html`、`alembic/env.py`

用户提出：账本里按天、请求日志、网站等随着使用可能爆炸式增长，需要能不间断运行 30 年不维护也能正常使用。

- [x] **Step 1: 证书覆盖 30 年**。CA 40 年、叶证书 35 年；CA 剩余有效期不够时启动自动换新，旧的 CA 留在信任文件里
- [x] **Step 2: 请求记录的数量有节制**。后台维护随两个监听一起启动和停止。这一步最初做的是“超过上限就删”，后来按用户意见改成了按年归档，见 Task 12
- [x] **Step 3: 查询走索引**。`ts`、`domain` 建索引，按天查询改成时间范围；测试用 `EXPLAIN QUERY PLAN` 确认真的用上了索引
- [x] **Step 4: 网站列表分页**，每页 100 条；被查询次数存在 `sites.check_count`
- [x] **Step 5: 启动时核对数据库结构**，和模型不一致就拒绝启动
- [x] **Step 6: 两个迁移**，一张表一个文件；测试在临时数据库上真的跑迁移
- [x] **Step 7: 全量测试**：`uv run pytest -q`，`47 passed`
- [x] **Step 8: 100 万条请求、5000 个网站实测**，数字见设计文档第 16 节
- [x] **Step 9: 浏览器里检查账本页 16 项**：两个列表的翻页、搜索、拦截开关、页面间跳转、窄屏

**产出代码** `claude_stub/maintenance.py`

```python
"""后台维护：把保留窗口之外的请求记录按年归档，主库里始终只有最近两年的数据。"""
import asyncio
import datetime as dt
import logging
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from claude_stub import db
from claude_stub.config import ARCHIVE_DIR

logger = logging.getLogger("claude_stub.maintenance")

# 两次维护之间的间隔，单位秒。
INTERVAL_SECONDS = 6 * 3600

# 归档表和主库的 requests 用同一组列。写明列名，不依赖两边列的物理顺序。
COLUMNS = ", ".join(db.RequestRecord.__table__.columns.keys())


def retention_start(now: dt.datetime) -> dt.datetime:
    """主库里的请求记录从这个时刻起保留。在 2026 年就是 2025-01-01：今年和去年两年。"""
    return dt.datetime(now.year - 1, 1, 1)


async def archive_old_requests(archive_dir: Path, now: dt.datetime | None = None) -> dict[int, int]:
    """把保留窗口之前、整年的请求记录搬到归档文件里。返回 {年份: 条数}，没有要搬的就是空字典。

    每个年份一个文件 requests-<年份>.db，表结构和主库的 requests 一样。
    搬移分两步：先写归档，再从主库删。重复执行是安全的：归档里已经有同一行就跳过，主库只删归档里确实有的行。
    所以中途被打断，下一次会接着做完，不丢行，也不会重复。
    """
    now = now or dt.datetime.now()
    window = retention_start(now)
    # 比较时用不带小数秒的时间字符串，这样主库里带不带小数秒的记录都能被准确地划分到年份里。
    async with db.sessions()() as session:
        years = [
            int(row[0])
            for row in await session.execute(
                text("SELECT DISTINCT strftime('%Y', ts) FROM requests WHERE ts < :start"),
                {"start": f"{window.year}-01-01 00:00:00"},
            )
        ]
    archived = {}
    for year in years:
        if year >= window.year:  # 保留窗口里的年份不归档
            continue
        count = await _archive_year(archive_dir, year)
        if count:
            archived[year] = count
    return archived


async def _archive_year(archive_dir: Path, year: int) -> int:
    """把某一年的请求记录搬到 archive_dir/requests-<年份>.db，返回从主库删掉的条数。"""
    archive_dir.mkdir(parents=True, exist_ok=True)
    path = archive_dir / f"requests-{year}.db"
    archive_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    try:
        async with archive_engine.begin() as connection:
            # 归档文件可能是上一次执行到一半留下的，所以建表前先检查，已经存在就不动它。
            await connection.run_sync(db.RequestRecord.__table__.create, checkfirst=True)
    finally:
        await archive_engine.dispose()
    bounds = {"start": f"{year}-01-01 00:00:00", "end": f"{year + 1}-01-01 00:00:00"}
    async with db.engine().connect() as connection:
        await connection.execute(text("ATTACH DATABASE :path AS archive"), {"path": str(path)})
        try:
            await _copy_to_archive(connection, bounds)
            removed = await _remove_archived(connection, bounds)
            await connection.commit()
        except Exception:
            await connection.rollback()
            raise
        finally:
            await connection.execute(text("DETACH DATABASE archive"))
    return removed


async def _copy_to_archive(connection, bounds: dict) -> None:
    """把某一年的行写进归档。归档里已经有同一行就跳过。"""
    await connection.execute(
        text(
            f"INSERT OR IGNORE INTO archive.requests ({COLUMNS}) "
            f"SELECT {COLUMNS} FROM main.requests WHERE ts >= :start AND ts < :end"
        ),
        bounds,
    )


async def _remove_archived(connection, bounds: dict) -> int:
    """从主库删掉归档里确实已有的那一年的行，返回删掉的条数。"""
    result = await connection.execute(
        text(
            "DELETE FROM main.requests WHERE ts >= :start AND ts < :end "
            "AND id IN (SELECT id FROM archive.requests)"
        ),
        bounds,
    )
    return result.rowcount


async def run_once() -> dict[int, int]:
    """跑一轮维护：把保留窗口之外的请求记录按年归档，更新查询优化器的统计信息。返回 {年份: 条数}。"""
    archived = await archive_old_requests(ARCHIVE_DIR)
    async with db.sessions()() as session:
        await session.execute(text("PRAGMA optimize"))
        await session.commit()
    for year, count in archived.items():
        logger.info("已把 %s 年的 %s 条请求记录归档到 %s", year, count, ARCHIVE_DIR / f"requests-{year}.db")
    return archived


async def run_forever(stop: asyncio.Event) -> None:
    """启动时跑一次，之后按间隔重复，直到 stop 被设置。某一轮失败不影响后面的轮次。"""
    while True:
        try:
            await run_once()
        except Exception:
            logger.exception("后台维护这一轮失败，下一轮再试")
        try:
            await asyncio.wait_for(stop.wait(), timeout=INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            continue
        return
```

**产出代码** `claude_stub/tests/test_maintenance.py`

```python
import asyncio
import datetime as dt
import sqlite3
from pathlib import Path

from claude_stub import db, maintenance
from claude_stub.tests.conftest import record

NOW = dt.datetime(2026, 6, 15, 12, 0, 0)


async def put(year: int, domain: str | None = None) -> None:
    await db.record_request(**record(ts=dt.datetime(year, 3, 1, 10, 0, 0), domain=domain or f"site{year}.example"))


def rows_by_year(database: Path) -> dict[str, int]:
    connection = sqlite3.connect(database)
    try:
        return dict(connection.execute("SELECT strftime('%Y', ts), COUNT(*) FROM requests GROUP BY 1").fetchall())
    finally:
        connection.close()


def test_retention_window_starts_on_new_year_s_day_of_the_previous_year():
    assert maintenance.retention_start(dt.datetime(2026, 12, 31, 23, 59)) == dt.datetime(2025, 1, 1)
    assert maintenance.retention_start(dt.datetime(2027, 1, 1, 0, 0)) == dt.datetime(2026, 1, 1)


async def test_whole_years_before_the_window_move_to_one_archive_file_per_year(temp_db, tmp_path):
    for year in (2023, 2024, 2025, 2026):
        await put(year)

    archived = await maintenance.archive_old_requests(tmp_path / "archive", now=NOW)

    assert archived == {2023: 1, 2024: 1}
    assert sorted(path.name for path in (tmp_path / "archive").iterdir()) == ["requests-2023.db", "requests-2024.db"]
    assert rows_by_year(tmp_path / "archive" / "requests-2023.db") == {"2023": 1}
    assert rows_by_year(tmp_path / "archive" / "requests-2024.db") == {"2024": 1}
    assert (await db.list_requests("2025-03-01"))[0] == 1
    assert (await db.list_requests("2026-03-01"))[0] == 1


async def test_archived_rows_are_complete_and_readable_with_any_sqlite_tool(temp_db, tmp_path):
    await put(2024, "old.example")

    await maintenance.archive_old_requests(tmp_path / "archive", now=NOW)

    connection = sqlite3.connect(tmp_path / "archive" / "requests-2024.db")
    row = connection.execute(
        "SELECT method, path, domain, rtype, action, status, request_headers, response_body FROM requests"
    ).fetchone()
    columns = [info[1] for info in connection.execute("PRAGMA table_info(requests)")]
    indexes = {info[0] for info in connection.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    connection.close()
    assert row == (
        "GET", "/api/web/domain_info", "old.example", "GET /api/web/domain_info", "allowed", 200,
        '{"host": "api.anthropic.com"}', '{"can_fetch": true}',
    )
    assert columns == [column.name for column in db.RequestRecord.__table__.columns]
    assert {"ix_requests_ts", "ix_requests_domain"} <= indexes
    assert (await db.list_requests("2024-03-01")) == (0, [])


async def test_an_interrupted_run_is_finished_by_the_next_one_without_losing_or_duplicating_rows(temp_db, tmp_path, monkeypatch):
    await put(2024)
    archive_dir = tmp_path / "archive"

    async def forget_to_delete(*_args):
        return 0

    monkeypatch.setattr(maintenance, "_remove_archived", forget_to_delete)  # 上一次执行到“写了归档、还没删主库”就断了
    await maintenance.archive_old_requests(archive_dir, now=NOW)
    assert (await db.list_requests("2024-03-01"))[0] == 1
    assert rows_by_year(archive_dir / "requests-2024.db") == {"2024": 1}

    monkeypatch.undo()
    assert await maintenance.archive_old_requests(archive_dir, now=NOW) == {2024: 1}
    assert (await db.list_requests("2024-03-01")) == (0, [])
    assert rows_by_year(archive_dir / "requests-2024.db") == {"2024": 1}


async def test_records_of_a_year_are_archived_on_new_year_s_day_two_years_later(temp_db, tmp_path):
    # 2026 年的记录：整个 2027 年都还在保留窗口里，到 2028-01-01 窗口变成“2027-01-01 至今”时才归档。
    await put(2026)
    archive_dir = tmp_path / "archive"

    assert await maintenance.archive_old_requests(archive_dir, now=dt.datetime(2027, 12, 31, 23, 59)) == {}
    assert not archive_dir.exists()
    assert await maintenance.archive_old_requests(archive_dir, now=dt.datetime(2028, 1, 1, 0, 0)) == {2026: 1}
    assert (await db.list_requests("2026-03-01")) == (0, [])
    assert rows_by_year(archive_dir / "requests-2026.db") == {"2026": 1}


async def test_rows_inside_the_window_are_left_alone_and_no_archive_is_created(temp_db, tmp_path):
    await db.record_request(**record(ts=dt.datetime(2025, 1, 1, 0, 0, 1)))  # 保留窗口的第一天
    await db.record_request(**record(ts=NOW))

    assert await maintenance.archive_old_requests(tmp_path / "archive", now=NOW) == {}
    assert not (tmp_path / "archive").exists()
    assert (await db.list_requests("2025-01-01"))[0] == 1


async def test_site_counts_do_not_depend_on_archived_requests(temp_db, tmp_path):
    for _ in range(3):
        await db.touch_site("astral.sh")
    await put(2024, "astral.sh")

    await maintenance.archive_old_requests(tmp_path / "archive", now=NOW)

    assert (await db.list_sites())[1][0]["check_count"] == 3


async def test_one_round_runs_cleanly_and_reports_what_it_archived(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(maintenance, "ARCHIVE_DIR", tmp_path / "archive")
    await put(2026)

    assert await maintenance.run_once() == {}


async def test_maintenance_repeats_until_told_to_stop(temp_db, monkeypatch):
    runs = []

    async def fake_run_once():
        runs.append(1)

    monkeypatch.setattr(maintenance, "run_once", fake_run_once)
    monkeypatch.setattr(maintenance, "INTERVAL_SECONDS", 0.01)
    stop = asyncio.Event()
    task = asyncio.create_task(maintenance.run_forever(stop))
    while len(runs) < 3:
        await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(task, timeout=2)

    assert len(runs) >= 3
    assert task.done()


async def test_a_failing_round_does_not_stop_later_rounds(temp_db, monkeypatch, caplog):
    outcomes = iter([RuntimeError("database is locked"), None])

    async def flaky_run_once():
        outcome = next(outcomes)
        if outcome is not None:
            raise outcome

    monkeypatch.setattr(maintenance, "run_once", flaky_run_once)
    monkeypatch.setattr(maintenance, "INTERVAL_SECONDS", 0.01)
    stop = asyncio.Event()
    task = asyncio.create_task(maintenance.run_forever(stop))
    with caplog.at_level("ERROR", logger="claude_stub.maintenance"):
        await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, timeout=2)

    assert "database is locked" in caplog.text
```

**产出代码** `claude_stub/tests/test_migrations.py`

```python
"""在临时数据库上真的跑一遍迁移，确认迁移和模型对得上。模型改了而迁移没跟上时，这里会失败。"""
import asyncio
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config

from claude_stub import db
from claude_stub.config import ROOT_DIR

FIRST_REVISION = "20261203090000"


def alembic_config(db_path: Path) -> Config:
    config = Config(str(ROOT_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{db_path}")
    config.set_main_option("prepend_sys_path", str(ROOT_DIR))
    config.attributes["configure_logger"] = False
    return config


def insert_old_shape_rows(db_path: Path) -> None:
    """按最初那版表结构写入数据：sites 还没有 check_count 列。"""
    statements = [
        "INSERT INTO sites (host, blocked, first_seen_at, last_seen_at) VALUES ('astral.sh', 0, '2026-12-03 09:00:00', '2026-12-03 09:05:00')",
        "INSERT INTO sites (host, blocked, first_seen_at, last_seen_at) VALUES ('docs.python.org', 1, '2026-12-03 09:01:00', '2026-12-03 09:01:00')",
    ]
    for second, domain in enumerate(["astral.sh", "astral.sh", "docs.python.org"]):
        statements.append(
            "INSERT INTO requests (ts, method, path, domain, rtype, action, status, rule) VALUES "
            f"('2026-12-03 09:0{second}:00', 'GET', '/api/web/domain_info', '{domain}', "
            f"'GET /api/web/domain_info', 'allowed', 200, 'domain_info')"
        )
    connection = sqlite3.connect(db_path)
    connection.executescript(";\n".join(statements) + ";")
    connection.close()


async def test_migrations_bring_a_fresh_database_in_line_with_the_models(tmp_path):
    db_path = tmp_path / "fresh.db"

    await asyncio.to_thread(command.upgrade, alembic_config(db_path), "head")
    db.configure(f"sqlite+aiosqlite:///{db_path}")
    try:
        assert await db.schema_matches_models() == []
    finally:
        await db.dispose()


async def test_upgrading_an_existing_database_keeps_its_data_and_backfills_check_counts(tmp_path):
    db_path = tmp_path / "old.db"
    await asyncio.to_thread(command.upgrade, alembic_config(db_path), FIRST_REVISION)
    insert_old_shape_rows(db_path)

    await asyncio.to_thread(command.upgrade, alembic_config(db_path), "head")
    db.configure(f"sqlite+aiosqlite:///{db_path}")
    try:
        assert await db.schema_matches_models() == []
        sites = {site["host"]: site for site in (await db.list_sites())[1]}
        assert (sites["astral.sh"]["check_count"], sites["astral.sh"]["blocked"]) == (2, False)
        assert (sites["docs.python.org"]["check_count"], sites["docs.python.org"]["blocked"]) == (1, True)
        assert (await db.list_requests("2026-12-03"))[0] == 3
        assert await db.count_sites() == (2, 1)  # 计数器按原有数据回填
    finally:
        await db.dispose()
```

**产出代码** `alembic/versions/requests_20261203115010_add_indexes.py`

```python
"""requests: 给 ts 和 domain 建索引

按天的查询都走 ts 的索引，请求表再大也不用逐行扫描。

Revision ID: requests_20261203115010
Revises: 20261203090000
Create Date: 2026-12-03 11:50:10
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'requests_20261203115010'
down_revision = '20261203090000'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Upgrade schema."""
    # IF NOT EXISTS：索引已经存在时这条迁移重复执行也不会出错。
    op.create_index(op.f('ix_requests_ts'), 'requests', ['ts'], unique=False, if_not_exists=True)
    op.create_index(op.f('ix_requests_domain'), 'requests', ['domain'], unique=False, if_not_exists=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_requests_domain'), table_name='requests', if_exists=True)
    op.drop_index(op.f('ix_requests_ts'), table_name='requests', if_exists=True)
```

**产出代码** `alembic/versions/sites_20261203115110_add_check_count.py`

```python
"""sites: 加 check_count 列，存放被预检查询过的累计次数

次数存在网站自己身上，读取时不用去数请求表；请求记录按上限清理后次数也不会丢。
已有的网站按请求表里现存的记录回填。

Revision ID: sites_20261203115110
Revises: requests_20261203115010
Create Date: 2026-12-03 11:51:10
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'sites_20261203115110'
down_revision = 'requests_20261203115010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Upgrade schema."""
    # SQLite 的 ADD COLUMN 不重写表。列带默认值 0，加完后旧行自动是 0，随后回填。
    with op.batch_alter_table('sites') as batch:
        batch.add_column(sa.Column('check_count', sa.Integer(), nullable=False, server_default=sa.text('0')))
    # 回填用相关子查询按行更新，重复执行结果相同。
    op.execute(
        'UPDATE sites SET check_count = '
        '(SELECT COUNT(*) FROM requests WHERE requests.domain = sites.host)'
    )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('sites') as batch:
        batch.drop_column('check_count')
```
---

### Task 11: 拆成独立项目

**Files:**
- Create: `pyproject.toml`、`claude_stub/logging_setup.py`
- Modify: `claude_stub/config.py`、`claude_stub/pages.py`、`claude_stub/__main__.py`、`README.md`

原目录里混着别的脚本和文件，不适合直接推送。按用户说的单独新建项目，用 uv 管理依赖。

- [x] **Step 1: `uv init`、`uv add`**，依赖版本和原来验证过的一致
- [x] **Step 2: 包自包含**：路径常量和日志配置收进包里，不再依赖原目录的模块
- [x] **Step 3: 带数据升级**：用 `sqlite3` 的在线备份取副本，在副本上执行迁移，原有记录保留
- [x] **Step 4: 全量测试**：`uv run pytest -q`，`47 passed`

**产出代码** `pyproject.toml`

```toml
[project]
name = "claude-stub"
version = "0.1.0"
description = "本机冒充 api.anthropic.com 应答 Claude Code 的 WebFetch 域名预检，并把每个请求和返回入库"
requires-python = ">=3.12"
dependencies = [
    "aiosqlite>=0.22.1",
    "alembic>=1.20.1",
    "cryptography>=51.0.0",
    "fastapi>=0.165.0",
    "markdown-it-py>=4.3.0",
    "sqlalchemy[asyncio]>=2.1.9",
    "uvicorn>=0.55.0",
]

[dependency-groups]
dev = [
    "httpx==0.28.1",
    "pytest>=9.2.0",
    "pytest-asyncio>=1.5.0",
]

[tool.pytest.ini_options]
testpaths = ["claude_stub/tests"]
pythonpath = ["."]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
# 测试用 pytest-asyncio；anyio 自带的 pytest 插件用不到，且在 pytest 9 下会报弃用警告。
addopts = "-p no:anyio"
```

**产出代码** `claude_stub/logging_setup.py`

```python
"""日志配置：文件按天轮转，同时输出到控制台。

调用 setup_logging() 即可，在服务启动时调用一次。目录不存在会自动创建。
"""
import logging
from logging.handlers import TimedRotatingFileHandler

from claude_stub.config import LOG_DIR

LOG_FORMAT = "%(asctime)s | %(levelname)-6s | %(name)s | %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"
LOG_BACKUP_COUNT = 1095  # 3 年 ≈ 365*3


def setup_logging() -> None:
    """初始化全局日志配置。

    - 文件：{LOG_DIR}/app.log，按天午夜轮转，保留 3 年
    - 控制台：stderr，同样的格式
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT)
    file_handler = TimedRotatingFileHandler(
        LOG_DIR / "app.log",
        when="midnight",
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=[file_handler, console_handler])
```
---

---

### Task 12: 请求记录按年归档

**Files:**
- Modify: `claude_stub/maintenance.py`、`claude_stub/config.py`、`README.md`、`docs/qa.md`
- Test: `claude_stub/tests/test_maintenance.py`

用户否掉了“请求记录上限”，提出：主库存最近两年，比如 2026 年保留 2025-01-01 到当前的，其余按年归档；网站列表不设上限；统计只统计最近的。先判断可行，再实现。

判断：可行。做法和不做按年分表、不给网站分表的理由见设计文档第 14 节。

实现：`archive_old_requests` 把保留窗口之前整年的记录搬到 `ARCHIVE_DIR/requests-<年份>.db`。先写归档，再删主库，两步都按 id 对齐，重复执行安全。年份的比较用不带小数秒的时间字符串，主库里带不带小数秒的记录都能准确划分。归档文件建表时先检查表在不在，这是被打断后重跑测试抓出来的问题：`Table.create` 默认不检查。

- [x] **Step 1: 写测试，确认失败**（`AttributeError`，函数还不存在）
- [x] **Step 2: 写实现，确认通过**：`uv run pytest -q`，`49 passed`
- [x] **Step 3: 100 万条实测**：2024 年 60 万条，2025 和 2026 年各 20 万条。归档 2024 年用了 5.3 秒，归档文件里的行数、id 之和、字节数之和、起止时间都和归档前的主库一致；再执行一次没有东西可归档
---

### Task 13: 网站表支撑千万行

**Files:**
- Create: `alembic/versions/sites_20261203130843_add_list_indexes.py`、`alembic/versions/counters_20261203132453_add_site_counters.py`
- Modify: `claude_stub/db.py`、`claude_stub/static/index.html`、`claude_stub/tests/test_db.py`、`claude_stub/tests/test_maintenance.py`、`claude_stub/tests/test_migrations.py`
- Test: `claude_stub/tests/test_db.py`

用户指出两处：第一次归档是 2028-01-01，不是 2027 年；网站 30 年可能超过百万甚至千万行，慢一点没关系，只要不出错。

归档时间。`retention_start` 取上一年的 1 月 1 日，2026 年的记录到 2028-01-01 才出保留窗口，代码本来就是对的。错的是 README 里“某一年的记录在它结束后的下一年里被归档”这句话，已改，并补了一个测试把这个时间点固定下来。

网站规模。先在 1000 万行的临时库上实测，再按测到的问题改。数字和原因见设计文档第 17 节。

- [x] **Step 1: 列表和统计不随行数变慢**。`last_seen_at`、`blocked` 上建索引，两个迁移各建一个；总数和被拦截数记在 `counters` 表里，由 `sites` 表上的触发器增减，绕过服务直接用 SQL 改表也跟着变。测试覆盖计数器的增、减、改，以及列表和总数确实走索引
- [x] **Step 2: 并发预检**。同一个新网站的 20 个预检同时到达，原先两个请求都判断“还没有这个网站”，其中一个插入时撞上唯一约束。新建和累加改成一条 UPSERT 语句
- [x] **Step 3: 搜索拆成两条语句**。数总数和取本页合成一条时，数据库要先把所有命中的行攒进临时文件，命中 1000 万行时实测涨到 894 MB。拆开后没有中间文件。测试先失败（只有一条语句），写完后通过；断言搜索是两条语句、不含 `OVER`
- [x] **Step 4: 账本页只认最后一次请求的结果**。搜索慢到秒级后，先发的请求可能后到，把新结果覆盖成旧结果。用无头 Chrome 复现了，加上请求序号和“搜索中…”之后 9 项检查全过
- [x] **Step 5: 全量测试**：`uv run pytest -q`，全部通过
- [x] **Step 6: 1000 万行实测**：搜索的匹配数和本页内容、每一页的内容、计数器里的两个数，都和直接用 SQL 查出来的一致

**产出代码** `alembic/versions/sites_20261203130843_add_list_indexes.py`

```python
"""sites: 给 last_seen_at 和 blocked 建索引

网站列表按最近发现倒序分页时走 last_seen_at 的索引，不用每次把整张表排一遍。
统计被拦截的网站数量时走 blocked 的索引，只扫被拦截的那几条。

Revision ID: sites_20261203130843
Revises: sites_20261203115110
Create Date: 2026-12-03 13:08:43
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'sites_20261203130843'
down_revision = 'sites_20261203115110'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Upgrade schema."""
    # IF NOT EXISTS：索引已经存在时这条迁移重复执行也不会出错。
    op.create_index(op.f('ix_sites_blocked'), 'sites', ['blocked'], unique=False, if_not_exists=True)
    op.create_index(op.f('ix_sites_last_seen_at'), 'sites', ['last_seen_at'], unique=False, if_not_exists=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_sites_last_seen_at'), table_name='sites', if_exists=True)
    op.drop_index(op.f('ix_sites_blocked'), table_name='sites', if_exists=True)
```

**产出代码** `alembic/versions/counters_20261203132453_add_site_counters.py`

```python
"""counters: 网站数量改由计数器和触发器维护

数网站总数时不再扫描 sites 表，网站再多都是常数时间。
新建 counters 表，两行：sites_total 和 sites_blocked，按 sites 表里现有的数据回填。
再在 sites 表上挂三个触发器，插入、删除、改拦截状态时自动增减。

Revision ID: counters_20261203132453
Revises: sites_20261203130843
Create Date: 2026-12-03 13:24:53
"""
from alembic import op
import sqlalchemy as sa

from claude_stub.db import SITE_COUNTER_TRIGGER_NAMES, SITE_COUNTER_TRIGGERS, SITES_BLOCKED, SITES_TOTAL

# revision identifiers, used by Alembic.
revision = 'counters_20261203132453'
down_revision = 'sites_20261203130843'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'counters',
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('value', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.PrimaryKeyConstraint('name'),
        if_not_exists=True,  # 表已经存在时不做任何事
    )
    # 回填按 sites 表当前的数据算一遍，重复执行结果相同。
    op.execute(f"INSERT OR REPLACE INTO counters (name, value) SELECT '{SITES_TOTAL}', COUNT(*) FROM sites")
    op.execute(
        f"INSERT OR REPLACE INTO counters (name, value) "
        f"SELECT '{SITES_BLOCKED}', COUNT(*) FROM sites WHERE blocked = 1"
    )
    for trigger in SITE_COUNTER_TRIGGERS:
        op.execute(trigger)


def downgrade() -> None:
    """Downgrade schema."""
    for name in SITE_COUNTER_TRIGGER_NAMES:
        op.execute(f'DROP TRIGGER IF EXISTS {name}')
    op.drop_table('counters')
```
---

### Task 14: 公开仓库，加上 GitHub Pages 文档站

**Files:**
- Create: `claude_stub/docs_site.py`、`claude_stub/tests/test_docs_site.py`、`.github/workflows/pages.yml`
- Modify: `claude_stub/config.py`、`.gitignore`、`README.md`
- Test: `claude_stub/tests/test_docs_site.py`

用户要求：完成后推送，仓库改为 public，加一个 Pages。“Pages”理解为文档站：把 `README.md` 和 `docs/qa.md` 渲染成静态网页发布出去。站点里只有这两个文档，没有账本，数据库和证书不进仓库。

- [x] **Step 1: 写测试，确认失败**（`ImportError`，模块还不存在）
- [x] **Step 2: 写实现，确认通过**。渲染和样式复用 `pages.py`。站点在仓库自己的子路径下，两个文档页之间用相对路径链接；导航里另有一个回到仓库的链接
- [x] **Step 3: 工作流**。推送到 `main` 时执行 `uv run python -m claude_stub.docs_site` 并发布。用到的 5 个 action 的版本是在 GitHub 上查过的：四个用大版本标签；`astral-sh/setup-uv` 没有维护大版本标签，写的是确切版本
- [x] **Step 4: 全量测试**：`uv run pytest -q`，`55 passed`
- [x] **Step 5: 提交并推送，仓库改为 public，开启 Pages**。工作流第一次运行就失败了：`astral-sh/setup-uv@v10` 解析不到，已改成确切版本。经过和重跑的结果见文末的验证记录

**产出代码** `claude_stub/docs_site.py`

```python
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
```

**产出代码** `claude_stub/tests/test_docs_site.py`

```python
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
```

**产出代码** `.github/workflows/pages.yml`

```yaml
# 文档站：把 README.md 和 docs/qa.md 渲染成静态网页，发布到 GitHub Pages。
# 每次推送到 main 都重新生成。生成的命令和本地一样：uv run python -m claude_stub.docs_site
name: 文档站

on:
  push:
    branches: [main]
  workflow_dispatch:

# 发布 Pages 需要这两个权限。
permissions:
  contents: read
  pages: write
  id-token: write

# 同一时间只发布一次，新的发布开始时取消还没完成的旧发布。
concurrency:
  group: pages
  cancel-in-progress: true

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      # setup-uv 没有维护大版本标签（v10 不存在），所以写确切的版本号。
      - uses: astral-sh/setup-uv@v10.4.1
      - run: uv sync --frozen
      - run: uv run python -m claude_stub.docs_site
      - uses: actions/configure-pages@v6
      - uses: actions/upload-pages-artifact@v5
        with:
          path: _site

  deploy:
    needs: build
    runs-on: ubuntu-latest
    environment:
      name: github-pages
      url: ${{ steps.deployment.outputs.page_url }}
    steps:
      - id: deployment
        uses: actions/deploy-pages@v5
```
---

## 验证记录（2026-12-03）

完成前跑了一遍整体验证脚本，10 个部分共 21 项检查，0 失败。

| 检查 | 结果 |
|---|---|
| `uv run pytest -q` | `24 passed`，无 warning |
| `uv run alembic check` | `No new upgrade operations detected`，当前版本 `20261203090000 (head)` |
| 启动 | 443 和 8789 两个监听就绪；启动日志提示 hosts 尚未生效 |
| TLS 链路 | 信任 CA 的请求返回 `{"can_fetch":true}`；不信任 CA 的被拒绝（curl 退出码 60）；未配置路径 404 |
| 控制台接口 | 请求数随应答增加；按天汇总、当日汇总、日志总数三者一致 |
| 网页交互 | 无头 Chrome 经调试协议点了 12 项（展开详情、拦截开关、搜索、日期按钮），全部通过 |
| Claude Code 端到端 | `claude -p` 用 WebFetch 抓到 astral.sh 的标题；预检请求到了本机桩并入库 |
| 拦截开关 | 拦截 astral.sh 后 WebFetch 返回 "Claude Code is unable to fetch from astral.sh"，记录为 `blocked`；改回后恢复 |
| 停止 | SIGINT 后退出码 0，443 释放，日志有“已停止”，无异常堆栈 |
| 全局配置 | `NODE_EXTRA_CA_CERTS` 已加；备份与现文件只差这一项 |

**还没有验证的一项：hosts 直连路径。**

Step 5 和 Step 6 跑的时候用户还没改 hosts，所以用了一个临时的 `HTTPS_PROXY` 转发器，把 Claude Code 对 `api.anthropic.com:443` 的连接引到本机 443。证书信任和应答格式这两点已经由它验证。hosts 改完后，连接走的是直连而不是代理，需要再跑一次同样的 `claude -p` 确认：

```
claude -p "用 WebFetch 工具抓取 https://astral.sh ，然后用一句话告诉我页面标题。"
```

同时在控制台 <http://127.0.0.1:39333> 看到一条新的 `GET /api/web/domain_info` 记录，即为通过。

**2026-12-03 补充：控制台端口改为 39333。**

用户要求不用 10000 以内的端口，控制台端口从 8789 改为 39333。桩的 443 是 Claude Code 请求里写死的，换不了。

改后重新验证：`uv run pytest -q` 24 passed；启动后 443 和 39333 在监听、8789 不再监听；新端口上接口和网页可用；停止后端口释放；数据库没有变化。上面“启动”一行里的 8789 是改端口之前那次验证的记录。

**2026-12-03 补充：hosts 直连路径已验证。**

用户执行了改 hosts 的两行命令。核对：`/etc/hosts` 里有 `127.0.0.1 api.anthropic.com`，系统解析器返回 `127.0.0.1`。随后在没有转发器、没有代理的环境里重跑了 Claude Code 端到端：

- 环境里去掉 `NODE_EXTRA_CA_CERTS`，只靠 `settings.json`：WebFetch 成功，数据库新增一条 `allowed` 记录，来源 `claude-code/2.1.332`。
- 把 `astral.sh` 改为拦截后重跑：WebFetch 返回 "Claude Code is unable to fetch from astral.sh"，数据库新增一条 `blocked` 记录。改回放行后桩接口恢复 `{"can_fetch":true}`。

至此没有未验证的环节。

**2026-12-03 补充：控制台的文档页面。**

另起一个只有控制台接口的临时实例，用无头 Chrome 走调试协议检查，23 项全部通过：

- 账本页：加了导航后原有的交互照常工作，展开详情、拦截开关、搜索都验证过。
- 常见问题、使用说明：内容来自对应的 Markdown 文件，表格和代码块渲染正确，用的是账本页的样式，导航标出当前页，源文件里的原生 HTML 没有被当成标签。
- 三个页面用导航互相跳转。窄屏下三个页面都没有横向溢出。

检查用的端口由系统分配，都在 10000 以上，用前确认空闲；连上调试端口后先核对是自己启动的实例。用户正在运行的服务没有被触碰。

**2026-12-03 补充：长期运行和独立项目。**

- 旧数据库带着数据升级：12 条请求、2 个网站都在，被查询次数按请求记录回填。
- 新项目试启动：旧服务占着 443，新服务在绑定端口处按预期退出，退出码 1。说明它之前的数据库结构核对和证书生成两步都通过了。
- 信任文件里并入了旧项目的 CA。只靠 `settings.json` 的 Claude Code 会话在证书路径切换后，对着还在运行的旧服务做 WebFetch，直接成功，切换没有空窗。

**2026-12-03 补充：请求记录按年归档。**

- 49 个测试通过。
- 100 万条实测：把一整年的 60 万条归档用了 5.3 秒，内容逐项核对一致。归档后主库文件还是 324 MB，空间由新记录复用。

**2026-12-03 补充：网站表支撑千万行；仓库公开，加上文档站。**

- 55 个测试通过，`uv run alembic check` 没有差异。
- 1000 万个网站：各项耗时、搜索不再产生中间文件、结果和 SQL 一致，见设计文档第 17 节。
- 无头 Chrome 里 9 项检查全部通过。其中“先发后到的旧结果没有覆盖新结果”这一项，修改前失败，修改后通过。
- 公开之前扫了一遍要进仓库的 44 个文件和已有的提交历史：没有令牌和密钥，没有本机绝对路径。
- 仓库已改为 public，Pages 已开启，构建方式是 GitHub Actions，地址是 <https://abelwangyabo.github.io/claude-stub/>。
- 文档站的工作流第一次运行失败，停在任务的“Set up job”一步：`Unable to resolve action astral-sh/setup-uv@v10, unable to find version v10`。原因是这个仓库没有维护大版本标签，只有 `v1` 到 `v7`，而最新发布是 `v10.4.1`。我事先只查了“最新发布是哪个版本”，没有查“大版本标签存不存在”，另外四个 action 的大版本标签也因此没有被真正验证到。逐个查过之后确认：另外四个的都在，只有 `setup-uv` 要改成确切版本。
- 改成 `astral-sh/setup-uv@v10.4.1` 后推送，工作流第二次运行通过，两个任务的每一步都是 success。
- 从本机访问 <https://abelwangyabo.github.io/claude-stub/> 和它的 `qa.html`，都是 HTTP 200。取回的两个页面和本地执行 `uv run python -m claude_stub.docs_site` 生成的逐字节一致。本机直连 github.io 前两次超时，第三次成功。
