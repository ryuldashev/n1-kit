"""Tiny JSON-lines protocol over a local unix socket.

The daemon is the only process that owns the Telegram session; the CLI talks to it here.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
from pathlib import Path
from typing import Awaitable, Callable

Handler = Callable[[dict], Awaitable[dict]]


async def serve(path: Path, handler: Handler) -> asyncio.AbstractServer:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    async def on_conn(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await reader.readline()
            try:
                resp = await handler(json.loads(line))
            except Exception as e:  # report to the CLI, keep the daemon alive
                resp = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            writer.write((json.dumps(resp, ensure_ascii=False) + "\n").encode())
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_unix_server(on_conn, path=str(path))
    os.chmod(path, 0o600)
    return server


def call(path: Path, req: dict, timeout: float = 60) -> dict:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
    except (FileNotFoundError, ConnectionRefusedError):
        return {"ok": False, "error": "демон не запущен (n1 doctor)"}
    except OSError as e:
        return {"ok": False, "error": f"демон недоступен: {e}"}
    try:
        s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf)
    finally:
        s.close()
