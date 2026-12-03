"""控制台（端口见 config.CONSOLE_PORT）：JSON 接口和网页。"""
import datetime as dt
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from claude_stub import db, pages
from claude_stub.config import PAGE_SIZE, QA_PATH, README_PATH, STATIC_DIR

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def _today() -> str:
    return dt.date.today().isoformat()


@app.get("/")
async def index() -> HTMLResponse:
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(page.replace("<!--NAV-->", pages.nav("/")), headers={"Cache-Control": "no-store"})


@app.get("/readme")
async def readme() -> HTMLResponse:
    return HTMLResponse(pages.doc_page("/readme", README_PATH), headers={"Cache-Control": "no-store"})


@app.get("/qa")
async def qa() -> HTMLResponse:
    return HTMLResponse(pages.doc_page("/qa", QA_PATH), headers={"Cache-Control": "no-store"})


@app.get("/api/days")
async def days() -> list[dict[str, Any]]:
    return await db.list_days()


@app.get("/api/stats")
async def stats(date: str | None = None) -> dict[str, Any]:
    return await db.daily_stats(date or _today())


class BlockUpdate(BaseModel):
    blocked: bool


@app.get("/api/sites")
async def sites(search: str = "", page: int = Query(1, ge=1)) -> dict[str, Any]:
    """一页网站。total 是满足搜索条件的总数；site_total 和 blocked_total 是全部网站的总数和被拦截的数量。"""
    total, items = await db.list_sites(search, page, db.SITES_PAGE_SIZE)
    site_total, blocked_total = await db.count_sites()
    return {
        "total": total,
        "page": page,
        "page_size": db.SITES_PAGE_SIZE,
        "items": items,
        "site_total": site_total,
        "blocked_total": blocked_total,
    }


@app.put("/api/sites/{host}")
async def set_blocked(host: str, body: BlockUpdate) -> dict[str, Any]:
    return await db.set_blocked(db.normalize_host(host), body.blocked)


@app.get("/api/requests")
async def requests(
    date: str | None = None, rtype: str | None = None, domain: str | None = None, page: int = Query(1, ge=1)
) -> dict[str, Any]:
    total, items = await db.list_requests(date or _today(), rtype, domain, page, PAGE_SIZE)
    return {"total": total, "page": page, "page_size": PAGE_SIZE, "items": items}


@app.get("/api/requests/{request_id}")
async def request_detail(request_id: int) -> dict[str, Any]:
    record = await db.get_request(request_id)
    if record is None:
        raise HTTPException(status_code=404, detail="request not found")
    return record
