"""443 端口的桩接口：冒充官方域名。

到达这里的每个请求都写入数据库。命中已配置规则的请求给出应答，其它一律 404。
"""
import datetime as dt
import logging
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from claude_stub import db
from claude_stub.config import DOMAIN_INFO_PATH

logger = logging.getLogger("claude_stub.stub")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


async def _domain_info(domain: str | None) -> tuple[dict, int, str]:
    """规则 domain_info：域名入库，按是否被拦截返回 can_fetch。"""
    if not domain:
        return {"error": "missing domain"}, 400, "stub"
    site = await db.touch_site(db.normalize_host(domain))
    allowed = not site.blocked
    return {"can_fetch": allowed}, 200, "allowed" if allowed else "blocked"


@app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def handle(request: Request, path: str) -> JSONResponse:
    received_at = dt.datetime.now()
    body = await request.body()
    started = time.perf_counter()
    domain = request.query_params.get("domain")
    rule, error = None, None
    action = "not_configured"
    if request.method in ("GET", "HEAD") and f"/{path}" == DOMAIN_INFO_PATH:
        rule = "domain_info"
        try:
            payload, status, action = await _domain_info(domain)
        except Exception as exc:  # 数据库故障：记下来回 500，Claude Code 会按预检失败处理
            logger.exception("domain_info 处理失败")
            payload, status, action, error = {"error": "internal error"}, 500, "stub", repr(exc)
    else:
        payload = {"error": "not configured", "method": request.method, "path": f"/{path}"}
        status = 404
    response = JSONResponse(payload, status_code=status)
    duration_ms = round((time.perf_counter() - started) * 1000)
    try:
        await db.record_request(
            ts=received_at,
            method=request.method,
            path=f"/{path}",
            query=request.url.query or None,
            domain=db.normalize_host(domain) if domain else None,
            rtype=f"{request.method} /{path}",
            action=action,
            status=status,
            rule=rule,
            request_headers=dict(request.headers),
            request_body=body.decode("utf-8", "replace"),
            response_headers=dict(response.headers),
            response_body=response.body.decode("utf-8", "replace"),
            req_bytes=len(body),
            resp_bytes=len(response.body),
            duration_ms=duration_ms,
            error=error,
        )
    except Exception:
        logger.exception("请求记录写入失败")
    logger.info("%s -> %s%s", f"{request.method} /{path}", status, f" domain={domain} {action}" if rule else "")
    return response
