"""Multiplex independent MCP stdio channels over a container-private socket."""

import argparse
import os
from pathlib import Path
import socket
import sys
import threading
import time

SOCKET_PATH = Path("/tmp/redis-memory-mcp-private/mcp.sock")
IDLE_SECONDS = 300
READY_REQUEST = b"\0redis-memory-mcp-ready\n"
READY_RESPONSE = b"ready\n"


class SocketFile:
    """The async text operations used by the SDK's stdio transport."""

    def __init__(self, reader, writer, first_line):
        self.reader = reader
        self.writer = writer
        self.first_line = first_line

    def __aiter__(self):
        return self

    async def __anext__(self):
        line = self.first_line
        self.first_line = None
        if line is None:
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

    from memory_mcp import mcp

    path.parent.mkdir(mode=0o700)
    loop = asyncio.get_running_loop()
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
            first_line = await reader.readline()
            if first_line == READY_REQUEST:
                writer.write(READY_RESPONSE)
                await writer.drain()
                return
            if not first_line:
                return
            stream = SocketFile(reader, writer, first_line)
            async with stdio_server(stdin=stream, stdout=stream) as (requests, replies):
                # Use the same low-level server and initialization as MCPServer.run_stdio_async.
                server = mcp._lowlevel_server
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


def attach(path=SOCKET_PATH):
    with connect(path, timeout=3) as wire:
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
    parser.add_argument("command", choices=("serve", "ready", "attach"))
    args = parser.parse_args()
    if args.command == "serve":
        import asyncio

        asyncio.run(serve())
    elif args.command == "ready":
        ready()
    else:
        attach()


if __name__ == "__main__":
    main()
