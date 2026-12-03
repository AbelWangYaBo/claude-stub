import asyncio
import socket
import ssl

import httpx
import pytest

from claude_stub import certs, server

HOSTNAME = "localhost"


async def start_stub(certs_dir):
    """在临时端口上起真实的 TLS 桩，返回（端口，CA 文件，server 对象，运行中的任务）。"""
    paths = certs.ensure(certs_dir, HOSTNAME)
    sock = server.bind_wildcard_on_loopback(0)
    stub_server = server.make_stub_server(paths["leaf"], paths["leaf_key"])
    serving = asyncio.create_task(stub_server.serve(sockets=[sock]))
    while not stub_server.started:
        await asyncio.sleep(0.05)
    return sock.getsockname()[1], paths["ca"], stub_server, serving


async def stop_stub(stub_server, serving):
    stub_server.should_exit = True
    await serving


def test_bind_is_scoped_to_the_loopback_interface():
    sock = server.bind_wildcard_on_loopback(0)
    try:
        assert sock.getsockname()[0] == "0.0.0.0"
        assert sock.getsockopt(socket.IPPROTO_IP, server.IP_BOUND_IF) == socket.if_nametoindex("lo0")
    finally:
        sock.close()


async def test_stub_answers_domain_info_over_tls(tmp_path, temp_db):
    port, ca, stub_server, serving = await start_stub(tmp_path)
    url = f"https://{HOSTNAME}:{port}/api/web/domain_info"
    try:
        async with httpx.AsyncClient(verify=ssl.create_default_context(cafile=str(ca))) as client:
            response = await client.get(url, params={"domain": "astral.sh"})
        assert response.status_code == 200
        assert response.json() == {"can_fetch": True}

        async with httpx.AsyncClient(verify=ssl.create_default_context()) as client:  # 只信任系统证书库
            with pytest.raises(httpx.ConnectError):
                await client.get(url)
    finally:
        await stop_stub(stub_server, serving)


async def test_serve_runs_maintenance_and_stops_everything_when_a_listener_stops(tmp_path, temp_db):
    paths = certs.ensure(tmp_path, HOSTNAME)
    sock = server.bind_wildcard_on_loopback(0)
    stub_server = server.make_stub_server(paths["leaf"], paths["leaf_key"])
    console_server = server.make_console_server(port=0)
    events = []

    async def maintenance(stop):
        events.append("开始")
        await stop.wait()
        events.append("停止")

    serving = asyncio.create_task(
        server.serve(
            sock,
            paths["leaf"],
            paths["leaf_key"],
            maintenance=maintenance,
            stub_server=stub_server,
            console_server=console_server,
        )
    )
    try:
        while not (stub_server.started and console_server.started):
            await asyncio.sleep(0.05)
        assert events == ["开始"]

        stub_server.should_exit = True  # 和收到停止信号是同一个效果
        await asyncio.wait_for(serving, timeout=10)

        assert events == ["开始", "停止"]
        assert console_server.should_exit is True
    finally:
        stub_server.should_exit = console_server.should_exit = True
