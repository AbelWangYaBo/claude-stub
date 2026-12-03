import asyncio
import datetime as dt

from claude_stub import db, maintenance
from claude_stub.tests.conftest import record

TODAY = dt.date.today().isoformat()


async def test_pruning_keeps_only_the_newest_records_up_to_the_limit(temp_db):
    base = dt.datetime.now()
    for seconds in range(30):
        await db.record_request(**record(ts=base + dt.timedelta(seconds=seconds)))

    deleted = await maintenance.prune_requests(keep=10)

    total, items = await db.list_requests(TODAY)
    assert deleted == 20
    assert total == 10
    assert [item["id"] for item in items] == list(range(30, 20, -1))


async def test_nothing_is_deleted_while_under_the_limit(temp_db):
    await db.record_request(**record())
    await db.record_request(**record())

    assert await maintenance.prune_requests(keep=10) == 0
    assert (await db.list_requests(TODAY))[0] == 2


async def test_pruning_works_in_batches_and_deletes_everything_past_the_limit(temp_db):
    base = dt.datetime.now()
    for seconds in range(25):
        await db.record_request(**record(ts=base + dt.timedelta(seconds=seconds)))

    deleted = await maintenance.prune_requests(keep=5, batch=10)

    assert deleted == 20
    assert [item["id"] for item in (await db.list_requests(TODAY))[1]] == list(range(25, 20, -1))


async def test_site_counts_survive_pruning(temp_db):
    for _ in range(3):
        await db.touch_site("astral.sh")
    await db.record_request(**record())

    await maintenance.prune_requests(keep=0)

    assert (await db.list_requests(TODAY))[0] == 0
    assert (await db.list_sites())[1][0]["check_count"] == 3


async def test_one_round_runs_cleanly_and_reports_how_many_rows_it_deleted(temp_db):
    await db.record_request(**record())

    assert await maintenance.run_once() == 0  # 低于上限，不删任何东西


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
