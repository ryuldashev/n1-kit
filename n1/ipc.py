"""Tiny JSON-lines protocol over a local socket.

The daemon is the only process that owns the Telegram session; the CLI talks to it here.
POSIX: unix socket at `path`. Windows: TCP 127.0.0.1 on a random port; the port and a random
token are written next to `path` (n1.port / n1.token) and the token must be sent with every request.
"""
from __future__ import annotations

import asyncio
import json
import hmac
import os
import secrets
import socket
import sys
from pathlib import Path
from typing import Awaitable, Callable

Handler = Callable[[dict], Awaitable[dict]]


def use_tcp() -> bool:
    return sys.platform == "win32"


def _port_file(path: Path) -> Path:
    return Path(path).with_suffix(".port")


def _token_file(path: Path) -> Path:
    return Path(path).with_suffix(".token")


def _write_private(p: Path, text: str) -> None:
    p.write_text(text, encoding="ascii")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


async def serve(path: Path, handler: Handler) -> asyncio.AbstractServer:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tcp = use_tcp()
    token = secrets.token_hex(16)
    if not tcp and path.exists():
        path.unlink()

    async def on_conn(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await reader.readline()
            try:
                req = json.loads(line)
                if tcp and not hmac.compare_digest(str(req.pop("token", "")), token):
                    raise PermissionError("bad token")
                resp = await handler(req)
            except Exception as e:  # report to the CLI, keep the daemon alive
                resp = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            writer.write((json.dumps(resp, ensure_ascii=False) + "\n").encode())
            await writer.drain()
        finally:
            writer.close()

    if tcp:
        server = await asyncio.start_server(on_conn, host="127.0.0.1", port=0)
        port = server.sockets[0].getsockname()[1]
        _write_private(_token_file(path), token)
        _write_private(_port_file(path), str(port))
        return server
    server = await asyncio.start_unix_server(on_conn, path=str(path))
    os.chmod(path, 0o600)
    return server


def call(path: Path, req: dict, timeout: float = 60) -> dict:
    if use_tcp():
        try:
            port = int(_port_file(path).read_text().strip())
            req = dict(req, token=_token_file(path).read_text().strip())
        except (OSError, ValueError):
            return {"ok": False, "error": "демон не запущен (n1 doctor)"}
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        target = ("127.0.0.1", port)
    else:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        target = str(path)
    s.settimeout(timeout)
    try:
        s.connect(target)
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
    except (OSError, ValueError) as e:
        return {"ok": False, "error": f"демон оборвал связь: {e}"}
    finally:
        s.close()
