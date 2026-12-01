import asyncio
import json
import stat
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from stdio_broker import ready, serve


async def call(reader, writer, message_id, method, params=None):
    request = {"jsonrpc": "2.0", "id": message_id, "method": method}
    if params is not None:
        request["params"] = params
    writer.write(json.dumps(request).encode() + b"\n")
    await writer.drain()
    response = json.loads(await asyncio.wait_for(reader.readline(), timeout=3))
    assert response["id"] == message_id
    return response["result"]


@pytest.fixture
def local_socket():
    with TemporaryDirectory(prefix="rm84-", dir="/tmp") as directory:
        yield Path(directory) / "private" / "broker.sock"


@pytest.mark.asyncio
async def test_private_broker_keeps_peer_alive_then_exits_when_idle(local_socket):
    path = local_socket
    server = asyncio.create_task(serve(path, idle_seconds=0.25))
    clients = []
    try:
        async with asyncio.timeout(3):
            while not path.exists():
                await asyncio.sleep(0.01)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        await asyncio.to_thread(ready, path)
        for name in ("first", "peer"):
            reader, writer = await asyncio.open_unix_connection(path)
            clients.append((reader, writer))
            await call(reader, writer, 1, "initialize", {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": name, "version": "1"},
            })
            writer.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            await writer.drain()

        clients[0][1].transport.abort()
        peer_reader, peer_writer = clients[1]
        tools = await call(peer_reader, peer_writer, 2, "tools/list")
        assert {tool["name"] for tool in tools["tools"]} == {
            "kv_set", "kv_get", "kv_delete", "kv_list", "mem_save",
            "mem_search", "mem_list", "mem_delete", "search",
        }
        peer_writer.close()
        await peer_writer.wait_closed()
        await asyncio.wait_for(server, timeout=3)
        assert not path.exists()
    finally:
        for _, writer in clients:
            writer.close()
        if not server.done():
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)


@pytest.mark.asyncio
async def test_readiness_requires_an_acknowledgement(local_socket):
    local_socket.parent.mkdir()

    async def close_without_reply(reader, writer):
        await reader.readline()
        writer.close()
        await writer.wait_closed()

    async with await asyncio.start_unix_server(close_without_reply, path=local_socket):
        with pytest.raises(RuntimeError, match="acknowledge readiness"):
            await asyncio.to_thread(ready, local_socket)
