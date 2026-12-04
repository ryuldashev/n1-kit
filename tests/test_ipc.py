import asyncio
import tempfile
import threading
from pathlib import Path

import pytest

from n1 import ipc
from n1.daemon import is_public_entity


@pytest.fixture
def tmp_path():  # unix socket paths are limited to ~100 chars
    with tempfile.TemporaryDirectory(dir="/tmp") as d:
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
