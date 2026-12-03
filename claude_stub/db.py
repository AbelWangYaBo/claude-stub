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
