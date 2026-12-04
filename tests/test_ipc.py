import asyncio
import os
import tempfile
import threading
from pathlib import Path

import pytest

from n1 import ipc
from n1.daemon import is_public_entity


@pytest.fixture
def tmp_path():  # unix socket paths are limited to ~100 chars
    with tempfile.TemporaryDirectory(dir="/tmp" if os.name == "posix" else None) as d:
        yield Path(d)


def test_socket_roundtrip_with_fake_daemon(tmp_path):
    path = tmp_path / "n1.sock"
    sent = []

    async def fake(req):
        if req["cmd"] == "send":
            sent.append(req)
            return {"ok": True, "id": 7}
        if req["cmd"] == "boom":
            raise ValueError("nope")
        return {"ok": True, "echo": req}

    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def run():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(ipc.serve(path, fake))
        ready.set()
        loop.run_forever()

    th = threading.Thread(target=run, daemon=True)
    th.start()
    assert ready.wait(5)
    try:
        assert ipc.call(path, {"cmd": "send", "chat": "me", "text": "привет"}) == {"ok": True, "id": 7}
        assert sent[0]["text"] == "привет"
        assert ipc.call(path, {"cmd": "ping"})["echo"] == {"cmd": "ping"}
        r = ipc.call(path, {"cmd": "boom"})
        assert r["ok"] is False and "nope" in r["error"]
    finally:
        loop.call_soon_threadsafe(loop.stop)
        th.join(5)


def test_call_without_daemon(tmp_path):
    r = ipc.call(tmp_path / "none.sock", {"cmd": "ping"})
    assert r["ok"] is False


def test_public_entities_blocked():
    class E:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    assert is_public_entity(E(broadcast=True))
    assert is_public_entity(E(broadcast=False, megagroup=True, username="pub"))
    assert not is_public_entity(E(broadcast=False, megagroup=True, username=None))
    assert not is_public_entity(E())  # private user


def _roundtrip(path):
    async def fake(req):
        return {"ok": True, "echo": req}

    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def run():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(ipc.serve(path, fake))
        ready.set()
        loop.run_forever()

    th = threading.Thread(target=run, daemon=True)
    th.start()
    assert ready.wait(5)
    return loop, th


def test_tcp_roundtrip_windows_branch(tmp_path, monkeypatch):
    monkeypatch.setattr(ipc, "use_tcp", lambda: True)
    path = tmp_path / "n1.sock"
    loop, th = _roundtrip(path)
    try:
        assert (tmp_path / "n1.port").read_text().strip().isdigit()
        assert len((tmp_path / "n1.token").read_text().strip()) == 32
        assert ipc.call(path, {"cmd": "ping"}) == {"ok": True, "echo": {"cmd": "ping"}}  # token stripped before handler
        # wrong token is rejected
        (tmp_path / "n1.token").write_text("0" * 32)
        r = ipc.call(path, {"cmd": "ping"})
        assert r["ok"] is False and "bad token" in r["error"]
    finally:
        loop.call_soon_threadsafe(loop.stop)
        th.join(5)


def test_tcp_call_without_daemon(tmp_path, monkeypatch):
    monkeypatch.setattr(ipc, "use_tcp", lambda: True)
    assert ipc.call(tmp_path / "n1.sock", {"cmd": "ping"})["ok"] is False
    (tmp_path / "n1.port").write_text("1")  # stale port file, nothing listens
    (tmp_path / "n1.token").write_text("x")
    assert ipc.call(tmp_path / "n1.sock", {"cmd": "ping"})["ok"] is False


def test_call_survives_daemon_dropping_connection(tmp_path, monkeypatch):
    class Dropped:
        def __init__(self, *a): pass
        def settimeout(self, t): pass
        def connect(self, t): pass
        def sendall(self, b): pass
        def recv(self, n): raise ConnectionAbortedError(10053, "aborted")
        def close(self): pass

    monkeypatch.setattr(ipc, "use_tcp", lambda: False)
    monkeypatch.setattr(ipc.socket, "AF_UNIX", 1, raising=False)
    monkeypatch.setattr(ipc.socket, "socket", Dropped)
    r = ipc.call(tmp_path / "n1.sock", {"cmd": "stop"}, timeout=1)
    assert r["ok"] is False


def test_call_survives_empty_reply(tmp_path, monkeypatch):
    class Empty:
        def __init__(self, *a): pass
        def settimeout(self, t): pass
        def connect(self, t): pass
        def sendall(self, b): pass
        def recv(self, n): return b""
        def close(self): pass

    monkeypatch.setattr(ipc, "use_tcp", lambda: False)
    monkeypatch.setattr(ipc.socket, "AF_UNIX", 1, raising=False)
    monkeypatch.setattr(ipc.socket, "socket", Empty)
    assert ipc.call(tmp_path / "n1.sock", {"cmd": "stop"}, timeout=1)["ok"] is False
