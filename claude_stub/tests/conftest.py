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
