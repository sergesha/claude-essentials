import asyncio
import json
import stat
import struct
from unittest.mock import AsyncMock
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from session_settings import DEFAULTS
from stdio_broker import (
    ADMIT_REQUEST, ADMIT_RESPONSE, BACKEND_REQUEST, BACKEND_RESPONSE,
    MAX_SETTINGS_BYTES, READY_REQUEST, admission_frame, ready, serve,
)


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
async def test_private_broker_keeps_peer_alive_then_exits_when_idle(local_socket, monkeypatch):
    import memory_mcp

    async def no_keys(*args, **kwargs):
        for key in ():
            yield key

    routes = []

    def redis_client(settings):
        client = AsyncMock()
        client.scan_iter = no_keys
        client.hgetall.return_value = {b"value": settings.namespace.encode(), b"ttl_days": b"0"}
        client.ttl.return_value = -1
        client.session_url = settings.redis_url
        return client

    class EmptyIndex:
        def __init__(self, client, prefix, index, profile):
            routes.append((client.session_url, prefix, index, profile.dimension))

        async def ensure(self):
            return False

    monkeypatch.setattr(memory_mcp, "_redis", redis_client)
    monkeypatch.setattr(memory_mcp, "MemoryIndex", EmptyIndex)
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
        for name, dimension in (("first", "128"), ("peer", "512")):
            reader, writer = await asyncio.open_unix_connection(path)
            clients.append((reader, writer))
            writer.write(admission_frame({**DEFAULTS, "NAMESPACE": f" {name}! ",
                                         "REDIS_URL": f"redis://{name}:password@local/",
                                         "INDEX_NAME": f"idx:{name}", "EMBED_DIMENSION": dimension}))
            await writer.drain()
            assert await reader.readline() == ADMIT_RESPONSE
            await call(reader, writer, 1, "initialize", {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": name, "version": "1"},
            })
            writer.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            await writer.drain()

        async def session_calls(connection, name):
            own = await call(*connection, 2, "tools/call", {"name": "kv_get", "arguments": {"key": "same"}})
            assert name in own["content"][0]["text"]
            for shared in (False, True):
                result = await call(*connection, 3, "tools/call", {
                    "name": "search", "arguments": {"query": "q", "shared": shared, "scope": "test"},
                })
                assert result["content"][0]["text"] == "Nothing found in any memory store."

        await asyncio.gather(session_calls(clients[0], "first"), session_calls(clients[1], "peer"))
        assert set(routes) == {
            (f"redis://{name}:password@local/", f"ns:{area}:scope:test:mem:",
             f"idx:{name}:scope:{area}:test", dimension)
            for name, dimension in (("first", 128), ("peer", 512)) for area in ("", name)
        }
        clients[0][1].transport.abort()
        peer_reader, peer_writer = clients[1]
        tools = await call(peer_reader, peer_writer, 2, "tools/list")
        assert {tool["name"] for tool in tools["tools"]} == {
            "kv_set", "kv_get", "kv_delete", "kv_list", "mem_save",
            "mem_search", "mem_list", "mem_delete", "search",
        }
        for tool in tools["tools"]:
            assert not ({"ctx", "namespace", "redis_url"} & tool["inputSchema"]["properties"].keys())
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
        await reader.readexactly(len(READY_REQUEST))
        writer.close()
        await writer.wait_closed()

    async with await asyncio.start_unix_server(close_without_reply, path=local_socket):
        with pytest.raises(RuntimeError, match="acknowledge readiness"):
            await asyncio.to_thread(ready, local_socket)


@pytest.mark.asyncio
async def test_broker_rejects_mcp_and_invalid_frames_before_admission(local_socket):
    server = asyncio.create_task(serve(local_socket, idle_seconds=0.25))
    try:
        async with asyncio.timeout(3):
            while not local_socket.exists():
                await asyncio.sleep(0.01)
            body = json.dumps({**DEFAULTS, "UNTRUSTED": "value"}).encode()
            for rejected in (b'{"jsonrpc":"2.0"}\n', b"RMS1A",
                             ADMIT_REQUEST + struct.pack("!I", MAX_SETTINGS_BYTES + 1),
                             ADMIT_REQUEST + struct.pack("!I", len(body)) + body):
                reader, writer = await asyncio.open_unix_connection(local_socket)
                writer.write(rejected)
                await writer.drain()
                assert await reader.read(1) == b""
                writer.close()
                await writer.wait_closed()
        await asyncio.wait_for(server, timeout=3)
    finally:
        if not server.done():
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)


@pytest.mark.parametrize("name,value", [
    ("REDIS_URL", "https://private:secret@host"),
    ("EMBED_URL", "https://private:secret@host:invalid"),
    ("INDEX_NAME", "bad\nindex"),
    ("CHUNK_MAX_TOKENS", "0"),
    ("EMBED_DIMENSION", "64"),
])
def test_invalid_session_settings_are_rejected_without_disclosing_values(name, value):
    with pytest.raises(ValueError) as error:
        admission_frame({**DEFAULTS, name: value})
    assert name in str(error.value)
    assert "secret" not in str(error.value)

@pytest.mark.asyncio
async def test_backend_lease_serializes_launches_and_keeps_cold_broker_alive(local_socket):
    server = asyncio.create_task(serve(local_socket, idle_seconds=0.1))
    clients = []
    try:
        async with asyncio.timeout(3):
            while not local_socket.exists():
                await asyncio.sleep(0.01)
            for _ in range(2):
                reader, writer = await asyncio.open_unix_connection(local_socket)
                clients.append((reader, writer))
                writer.write(BACKEND_REQUEST)
                await writer.drain()
            assert await clients[0][0].readline() == BACKEND_RESPONSE
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(clients[1][0].readline(), 0.2)
            assert not server.done()
            clients[0][1].transport.abort()
            assert await clients[1][0].readline() == BACKEND_RESPONSE
            clients[1][1].close()
            await clients[1][1].wait_closed()
            await server
    finally:
        for _, writer in clients:
            writer.close()
        if not server.done():
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)
