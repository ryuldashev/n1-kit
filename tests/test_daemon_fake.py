import asyncio
from types import SimpleNamespace

from n1.daemon import Daemon


class FakeClient:
    def __init__(self, entity):
        self.entity, self.sent = entity, []

    async def get_input_entity(self, ref):
        return ref

    async def get_entity(self, peer):
        return self.entity

    async def send_message(self, peer, text, reply_to=None):
        self.sent.append((peer, text))
        return SimpleNamespace(id=900 + len(self.sent))


def make(entity, cfg):
    d = Daemon()
    d.client, d.me = FakeClient(entity), SimpleNamespace(id=111)
    return d


def test_send_marks_own_and_blocks_public(cfg):
    d = make(SimpleNamespace(broadcast=False), cfg)
    r = asyncio.run(d.on_ipc({"cmd": "send", "chat": "123", "text": "hi"}))
    assert r == {"ok": True, "id": 901} and 901 in d.own_sent  # own sends never re-trigger

    d = make(SimpleNamespace(broadcast=True), cfg)
    r = asyncio.run(d.on_ipc({"cmd": "send", "chat": "123", "text": "hi"}))
    assert not r["ok"] and "BLOCKED" in r["error"] and d.client.sent == []


def test_pause_blocks_send(cfg):
    from n1 import config
    config.kill_path().touch()
    d = make(SimpleNamespace(broadcast=False), cfg)
    assert not asyncio.run(d.on_ipc({"cmd": "send", "chat": "me", "text": "x"}))["ok"]
