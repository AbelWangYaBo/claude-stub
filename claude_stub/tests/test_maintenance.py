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
