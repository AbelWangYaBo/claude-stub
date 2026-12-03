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
    assert len(hits) == 10


async def test_site_totals_count_every_site_not_just_one_page(temp_db):
    for i in range(5):
        await db.touch_site(f"site{i}.example")
    await db.set_blocked("site0.example", True)
    await db.set_blocked("site1.example", True)

    assert await db.count_sites() == (5, 2)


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
