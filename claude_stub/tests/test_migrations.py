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
