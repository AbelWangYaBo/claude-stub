"""启动入口：uv run python -m claude_stub"""
import asyncio
import logging
import socket
import sys

from claude_stub import certs, db, maintenance, server
from claude_stub.config import CERT_DIR, CONSOLE_HOST, CONSOLE_PORT, DATA_DIR, OFFICIAL_HOST, STUB_PORT
from claude_stub.logging_setup import setup_logging

logger = logging.getLogger("claude_stub")

HOSTS_COMMAND = (
    "  grep -q 'api.anthropic.com' /etc/hosts || echo '127.0.0.1 api.anthropic.com' | sudo tee -a /etc/hosts\n"
    "  sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder"
)


def _hosts_notice() -> str | None:
    """官方域名没有解析到本机时返回提醒文字；正常时返回 None。"""
    try:
        resolved = {
            info[4][0]
            for info in socket.getaddrinfo(OFFICIAL_HOST, STUB_PORT, socket.AF_INET, socket.SOCK_STREAM)
        }
    except socket.gaierror:
        resolved = set()
    if resolved == {"127.0.0.1"}:
        return None
    where = "、".join(sorted(resolved)) or "（解析不出）"
    return (
        f"{OFFICIAL_HOST} 现在解析到 {where}，不是本机，Claude Code 的请求到不了这里。执行下面两行把域名指过来：\n"
        f"{HOSTS_COMMAND}"
    )


async def run() -> None:
    problems = await db.schema_matches_models()
    if problems:
        logger.error("数据库结构和代码不一致，先执行：uv run alembic upgrade head\n  " + "\n  ".join(problems))
        sys.exit(2)
    paths = certs.ensure(CERT_DIR, OFFICIAL_HOST)
    if paths["ca_renewed"]:
        logger.warning("本机 CA 的剩余有效期不够，已换了一个新的。旧的 CA 还留在 ca.pem 里，已经在运行的 Claude Code 会话不用重开。")
    try:
        sock = server.bind_wildcard_on_loopback(STUB_PORT)
    except OSError as exc:
        logger.error("无法监听 %s 端口：%s", STUB_PORT, exc)
        sys.exit(1)
    logger.info("桩接口已就绪：https://%s （本机 %s 端口）", OFFICIAL_HOST, STUB_PORT)
    logger.info("控制台：http://%s:%s", CONSOLE_HOST, CONSOLE_PORT)
    logger.info("Claude Code 需要这个环境变量才会信任本机证书：NODE_EXTRA_CA_CERTS=%s", paths["ca"])
    notice = _hosts_notice()
    if notice:
        logger.warning(notice)
    await server.serve(sock, paths["leaf"], paths["leaf_key"], maintenance=maintenance.run_forever)


def main() -> None:
    setup_logging()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db.configure()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    logger.info("已停止")


if __name__ == "__main__":
    main()
