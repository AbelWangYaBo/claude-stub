"""两个监听：443 上冒充官方域名的 TLS 桩，以及控制台。"""
import asyncio
import socket
from collections.abc import Awaitable, Callable
from pathlib import Path

import uvicorn

from claude_stub import console, stub
from claude_stub.config import CONSOLE_HOST, CONSOLE_PORT

# macOS <netinet/in.h> 里的 IP_BOUND_IF：把套接字绑定到指定网卡。
IP_BOUND_IF = 25


def bind_wildcard_on_loopback(port: int, interface: str = "lo0") -> socket.socket:
    """在 port 上监听，并且只接受经过回环网卡的连接。

    macOS 不允许普通用户绑定 127.0.0.1:443 这种具体地址的低位端口，但允许绑定 0.0.0.0:443。
    绑定前用 IP_BOUND_IF 把监听限定在回环网卡上，局域网里的机器连不进来。
    端口被占用或系统不允许时抛 OSError。
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, socket.if_nametoindex(interface))
    sock.bind(("0.0.0.0", port))
    sock.listen(2048)
    sock.setblocking(False)
    return sock


def make_stub_server(certfile: Path, keyfile: Path) -> uvicorn.Server:
    config = uvicorn.Config(
        stub.app,
        ssl_certfile=str(certfile),
        ssl_keyfile=str(keyfile),
        lifespan="off",
        log_config=None,
        access_log=False,
    )
    return uvicorn.Server(config)


def make_console_server(host: str = CONSOLE_HOST, port: int = CONSOLE_PORT) -> uvicorn.Server:
    config = uvicorn.Config(
        console.app, host=host, port=port, lifespan="off", log_config=None, access_log=False
    )
    return uvicorn.Server(config)


async def serve(
    sock: socket.socket,
    certfile: Path,
    keyfile: Path,
    maintenance: Callable[[asyncio.Event], Awaitable[None]] | None = None,
    stub_server: uvicorn.Server | None = None,
    console_server: uvicorn.Server | None = None,
) -> None:
    """同时运行两个监听和后台维护，任何一个退出时其余的一起收尾。

    平时是收到 SIGINT 或 SIGTERM 时两个监听一起退出；某个监听启动失败时，另一个也不会独自留着。
    maintenance 收到一个事件，事件被设置时它应当结束。
    """
    stub = stub_server or make_stub_server(certfile, keyfile)
    console = console_server or make_console_server()
    stop = asyncio.Event()
    jobs = [asyncio.create_task(stub.serve(sockets=[sock])), asyncio.create_task(console.serve())]
    if maintenance is not None:
        jobs.append(asyncio.create_task(maintenance(stop)))
    try:
        await asyncio.wait(jobs[:2], return_when=asyncio.FIRST_COMPLETED)
    finally:
        stop.set()
        stub.should_exit = console.should_exit = True
        await asyncio.wait(jobs, timeout=10)
    for job in jobs[:2]:
        if not job.cancelled() and job.exception() is not None:
            raise job.exception()
