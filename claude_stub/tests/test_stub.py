import datetime as dt

import httpx
import pytest
from httpx import ASGITransport

from claude_stub import db, stub

TODAY = dt.date.today().isoformat()


@pytest.fixture
async def client(temp_db):
    async with httpx.AsyncClient(
        transport=ASGITransport(app=stub.app), base_url="https://api.anthropic.com"
    ) as client:
        yield client


async def test_domain_info_allows_new_site_and_records_everything(client):
    response = await client.get(
        "/api/web/domain_info", params={"domain": "Astral.sh."}, headers={"user-agent": "claude-cli/2.1.332"}
    )

    assert response.status_code == 200
    assert response.json() == {"can_fetch": True}
    assert [site["host"] for site in (await db.list_sites())[1]] == ["astral.sh"]
    _, items = await db.list_requests(TODAY)
    assert len(items) == 1
    assert (items[0]["rtype"], items[0]["action"], items[0]["status"], items[0]["rule"], items[0]["domain"]) == (
        "GET /api/web/domain_info",
        "allowed",
        200,
        "domain_info",
        "astral.sh",
    )
    detail = await db.get_request(items[0]["id"])
    assert detail["request_headers"]["user-agent"] == "claude-cli/2.1.332"
    assert detail["query"] == "domain=Astral.sh."
    assert detail["response_body"] == '{"can_fetch":true}'


async def test_domain_info_reports_blocked_site(client):
    await db.set_blocked("astral.sh", True)

    response = await client.get("/api/web/domain_info", params={"domain": "astral.sh"})

    assert response.json() == {"can_fetch": False}
    assert (await db.list_requests(TODAY))[1][0]["action"] == "blocked"


async def test_domain_info_without_domain_is_400(client):
    response = await client.get("/api/web/domain_info")

    assert response.status_code == 400


@pytest.mark.parametrize(
    "method,path",
    [("POST", "/api/event_logging/v2/batch"), ("GET", "/api/web/other"), ("PUT", "/api/web/domain_info")],
)
async def test_other_requests_are_recorded_and_answered_404(client, method, path):
    response = await client.request(
        method, path, content=b'{"a": 1}', headers={"content-type": "application/json"}
    )

    assert response.status_code == 404
    _, items = await db.list_requests(TODAY)
    assert len(items) == 1
    assert (items[0]["rtype"], items[0]["action"], items[0]["status"], items[0]["rule"]) == (
        f"{method} {path}",
        "not_configured",
        404,
        None,
    )
    detail = await db.get_request(items[0]["id"])
    assert (detail["request_body"], detail["req_bytes"]) == ('{"a": 1}', 8)


async def test_database_failure_answers_500_and_logs_it(client, monkeypatch, caplog):
    async def broken_touch_site(host):
        raise RuntimeError("disk full")

    monkeypatch.setattr(db, "touch_site", broken_touch_site)
    with caplog.at_level("ERROR", logger="claude_stub.stub"):
        response = await client.get("/api/web/domain_info", params={"domain": "astral.sh"})

    assert response.status_code == 500
    assert "disk full" in caplog.text
    _, items = await db.list_requests(TODAY)
    assert (items[0]["status"], items[0]["action"]) == (500, "stub")
