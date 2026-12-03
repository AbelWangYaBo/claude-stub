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
