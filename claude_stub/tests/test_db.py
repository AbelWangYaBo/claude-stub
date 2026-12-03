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
