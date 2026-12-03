"""后台维护：给请求记录的数量设上限，让数据库的大小不会随使用时间无限增长。"""
import asyncio
import logging

from sqlalchemy import func, select, text

from claude_stub import db

logger = logging.getLogger("claude_stub.maintenance")

# 最多保留的请求记录数，超出部分从最旧的删起。按每个会话预检十来个域名算，这个上限够用几十年。
REQUESTS_KEEP = 1_000_000
# 每批删除的条数。分批删，避免一个大事务长时间占着数据库，挡住正在应答的请求。
PRUNE_BATCH = 5_000
# 两次维护之间的间隔，单位秒。
INTERVAL_SECONDS = 6 * 3600


async def prune_requests(keep: int = REQUESTS_KEEP, batch: int = PRUNE_BATCH) -> int:
    """只保留最新的 keep 条请求记录，返回删掉的条数。"""
    async with db.sessions()() as session:
        newest = await session.scalar(select(func.max(db.RequestRecord.id))) or 0
    cutoff = newest - keep  # 保留 id 大于 cutoff 的记录
    deleted = 0
    while True:
        async with db.sessions()() as session:
            result = await session.execute(
                text(
                    "DELETE FROM requests WHERE id IN "
                    "(SELECT id FROM requests WHERE id <= :cutoff ORDER BY id LIMIT :batch)"
                ),
                {"cutoff": cutoff, "batch": batch},
            )
            await session.commit()
        count = result.rowcount
        if count == 0:
            return deleted
        deleted += count
        await asyncio.sleep(0)  # 让出控制权，不耽误正在处理的请求


async def run_once() -> int:
    """跑一轮维护：裁掉超出上限的请求记录，更新查询优化器的统计信息。返回删掉的条数。"""
    deleted = await prune_requests()
    async with db.sessions()() as session:
        await session.execute(text("PRAGMA optimize"))
        await session.commit()
    if deleted:
        logger.info("请求记录超过了保留上限，已删除最旧的 %s 条", deleted)
    return deleted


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
