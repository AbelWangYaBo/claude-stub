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
