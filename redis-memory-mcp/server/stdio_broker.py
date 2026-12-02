"""Multiplex independent MCP stdio channels over a container-private socket."""

import argparse
import json
import os
from pathlib import Path
import socket
import struct
import sys
import threading
import time

from session_settings import SessionSettings, environment

SOCKET_PATH = Path("/tmp/redis-memory-mcp-private/mcp.sock")
IDLE_SECONDS = 300
# This private transport is reachable only inside the launcher-owned container.
# No MCP method or stdin bytes can select a namespace or supply credentials.
READY_REQUEST = b"RMS2R"
BACKEND_REQUEST = b"RMS2B"
BACKEND_RESPONSE = b"locked\n"
ADMIT_REQUEST = b"RMS2A"
ADMIT_RESPONSE = b"accepted\n"
MAX_SETTINGS_BYTES = 64 * 1024
READY_RESPONSE = b"ready\n"


class SocketFile:
    """The async text operations used by the SDK's stdio transport."""

    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer

    def __aiter__(self):
        return self

    async def __anext__(self):
        line = await self.reader.readline()
        if not line:
            raise StopAsyncIteration
        return line.decode("utf-8", errors="replace")

    async def write(self, text):
        self.writer.write(text.encode("utf-8"))

    async def flush(self):
        await self.writer.drain()


async def serve(path=SOCKET_PATH, idle_seconds=IDLE_SECONDS):
    import asyncio

    from mcp.server.stdio import stdio_server

    from memory_mcp import session_server

    path.parent.mkdir(mode=0o700)
    loop = asyncio.get_running_loop()
    backend_lock = asyncio.Lock()
    active = 0
    admitting = True
    idle_since = loop.time()

    async def handle(reader, writer):
        nonlocal active, idle_since
        if not admitting:
            writer.close()
            return
        active += 1
        try:
            # Bound pre-MCP reads in both time and size. Malformed input and
            # credentials never appear in the event loop exception handler.
            try:
                async with asyncio.timeout(5):
                    header = await reader.readexactly(len(ADMIT_REQUEST))
                    if header == READY_REQUEST:
                        writer.write(READY_RESPONSE)
                        await writer.drain()
                        return
                if header == BACKEND_REQUEST:
                    # Only one launcher can reconcile the named Compose services.
                    # Waiting and holding the lease both keep a cold broker alive.
                    async with backend_lock:
                        writer.write(BACKEND_RESPONSE)
                        await writer.drain()
                        await reader.read(1)  # Adapter closes its socket on launcher EOF.
                    return
                if header != ADMIT_REQUEST:
                    return
                async with asyncio.timeout(5):
                    size, = struct.unpack("!I", await reader.readexactly(4))
                    if size > MAX_SETTINGS_BYTES:
                        return
                    settings = SessionSettings.parse(json.loads(await reader.readexactly(size)))
            except (ValueError, RecursionError, asyncio.IncompleteReadError, TimeoutError, ConnectionError):
                return

            server = session_server(settings)._lowlevel_server
            writer.write(ADMIT_RESPONSE)
            await writer.drain()
            stream = SocketFile(reader, writer)
            async with stdio_server(stdin=stream, stdout=stream) as (requests, replies):
                await server.run(requests, replies, server.create_initialization_options())
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass
            finally:
                active -= 1
                if not active:
                    idle_since = loop.time()

    previous_umask = os.umask(0o177)
    try:
        listener = await asyncio.start_unix_server(handle, path=path, limit=64 * 1024**2)
    finally:
        os.umask(previous_umask)
    try:
        async with listener:
            while active or loop.time() - idle_since < idle_seconds:
                await asyncio.sleep(min(idle_seconds, 1))
            admitting = False
    finally:
        path.unlink(missing_ok=True)
        path.parent.rmdir()


def connect(path, timeout):
    wire = socket.socket(socket.AF_UNIX)
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                wire.connect(os.fspath(path))
                return wire
            except (FileNotFoundError, ConnectionRefusedError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)
    except BaseException:
        wire.close()
        raise


def ready(path=SOCKET_PATH):
    # Confirm admission and renew the idle interval before Docker gets stdin.
    with connect(path, timeout=3) as wire:
        wire.settimeout(3)
        wire.sendall(READY_REQUEST)
        with wire.makefile("rb") as response:
            if response.readline(len(READY_RESPONSE) + 1) != READY_RESPONSE:
                raise RuntimeError("The Redis Memory broker did not acknowledge readiness.")


def backend_lease(path=SOCKET_PATH):
    with connect(path, timeout=3) as wire:
        wire.sendall(BACKEND_REQUEST)
        with wire.makefile("rb") as response:
            if response.readline(len(BACKEND_RESPONSE) + 1) != BACKEND_RESPONSE:
                raise RuntimeError("The Redis Memory broker did not grant the backend lease.")
        sys.stdout.buffer.write(BACKEND_RESPONSE)
        sys.stdout.buffer.flush()
        # The launcher owns the write end of this pipe. Normal exit, an
        # interrupted Compose, or a killed launcher closes it automatically.
        sys.stdin.buffer.read(1)


def admission_frame(values):
    SessionSettings.parse(values)
    body = json.dumps(values, separators=(",", ":")).encode()
    if len(body) > MAX_SETTINGS_BYTES:
        raise ValueError("Redis Memory session settings exceed the admission limit")
    return ADMIT_REQUEST + struct.pack("!I", len(body)) + body


def attach(path=SOCKET_PATH):
    with connect(path, timeout=3) as wire:
        wire.settimeout(5)
        wire.sendall(admission_frame(environment()))
        with wire.makefile("rb", buffering=0) as response:
            if response.readline(len(ADMIT_RESPONSE) + 1) != ADMIT_RESPONSE:
                raise RuntimeError("The Redis Memory broker rejected this session.")
        wire.settimeout(None)
        input_finished = threading.Event()

        def send_input():
            try:
                while data := os.read(sys.stdin.fileno(), 65536):
                    wire.sendall(data)
                input_finished.set()
                wire.shutdown(socket.SHUT_WR)
            except (BrokenPipeError, ConnectionResetError):
                pass

        threading.Thread(target=send_input, daemon=True).start()
        while data := wire.recv(65536):
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        if not input_finished.is_set():
            raise ConnectionError("The Redis Memory broker closed the MCP stream while the client was still connected.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("serve", "ready", "backend-lease", "attach"))
    args = parser.parse_args()
    if args.command == "serve":
        import asyncio

        asyncio.run(serve())
    elif args.command == "ready":
        ready()
    elif args.command == "backend-lease":
        backend_lease()
    else:
        attach()


if __name__ == "__main__":
    main()
