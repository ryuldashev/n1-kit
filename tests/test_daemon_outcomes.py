import asyncio
from types import SimpleNamespace

import pytest
from telethon.tl.types import User

from n1 import agent
from n1.daemon import Daemon


class FakeMsg:
    def __init__(self, i, text="x", out=False):
        self.id, self.text, self.out, self.voice, self.audio = i, text, out, None, None

    async def get_sender(self):
        return SimpleNamespace(first_name="Ann")


class FakeClient:
    def __init__(self):
        self.sent, self.reactions, self.fail_send, self.fail_history = [], [], 0, False

    async def __call__(self, req):
        self.reactions.append(req.reaction[0].emoticon)

    async def get_messages(self, chat, limit=10, max_id=None):
        if self.fail_history:
            raise RuntimeError("history boom")
        return []

    async def send_message(self, peer, text, reply_to=None):
        if self.fail_send:
            self.fail_send -= 1
            raise RuntimeError("send boom")
        self.sent.append(text)
        return SimpleNamespace(id=900 + len(self.sent))


@pytest.fixture
def d(cfg, monkeypatch):
    dm = Daemon()
    dm.client, dm.me = FakeClient(), SimpleNamespace(id=111)
    dm.mp = monkeypatch
    monkeypatch.setattr(dm, "cfg", lambda: cfg)
    dm.events = []
    monkeypatch.setattr("n1.daemon.telemetry.send", lambda ev, step="", error="", **k: dm.events.append((ev, step, error)))
    return dm


def event():
    async def get_chat():
        return SimpleNamespace(first_name="Ann")
    return SimpleNamespace(message=FakeMsg(5), chat_id=222, input_chat=222, get_chat=get_chat)


def go(d, cfg, run_agent):
    d.mp.setattr("n1.daemon.run_agent", run_agent)

    async def main():
        d.sem = asyncio.Semaphore(2)
        await d.handle(event(), cfg, "task", None)
    asyncio.run(main())


def terminal(d):
    return [e for e in d.events if e[0] in ("task_ok", "task_fail")]


def test_ok(d, cfg):
    go(d, cfg, lambda p, c: agent.AgentResult(True, "готово"))
    assert [e[0] for e in terminal(d)] == ["task_ok"] and "готово" in d.client.sent[0]
    assert d.client.reactions[-1] == "👌"


def test_agent_failure_reports_code_only(d, cfg):
    secret = "SECRET-MESSAGE-TEXT"
    go(d, cfg, lambda p, c: agent.AgentResult(False, "Причина: " + secret, "limit", "429"))
    assert terminal(d) == [("task_fail", "limit", "limit status=429")]
    assert not any(secret in str(x) for x in d.events)
    assert secret in d.client.sent[0] and d.client.reactions[-1] == "🤷"


def test_history_error_ends_visibly(d, cfg):
    d.client.fail_history = True
    go(d, cfg, lambda p, c: pytest.fail("must not run"))
    assert terminal(d) == [("task_fail", "internal", "internal status=-")]
    assert d.client.reactions == ["👀", "🤷"] and d.client.sent and "n1 report" in d.client.sent[0]
    assert "history boom" not in str(d.events)


def test_prompt_build_error(d, cfg, monkeypatch):
    monkeypatch.setattr("n1.daemon.build_prompt", lambda *a, **k: 1 / 0)
    go(d, cfg, lambda p, c: pytest.fail("must not run"))
    assert [e[0] for e in terminal(d)] == ["task_fail"] and d.client.reactions[-1] == "🤷"


def test_reply_send_failure_is_task_fail(d, cfg):
    d.client.fail_send = 1
    go(d, cfg, lambda p, c: agent.AgentResult(True, "готово"))
    assert terminal(d) == [("task_fail", "internal", "internal status=-")]
    assert d.client.reactions[-1] == "🤷"


def test_send_fails_every_time_does_not_crash(d, cfg):
    d.client.fail_send = 99
    go(d, cfg, lambda p, c: agent.AgentResult(False, "плохо", "auth", "401"))
    assert [e[0] for e in terminal(d)] == ["task_fail"] and d.client.reactions[-1] == "🤷"


def agent_writes_to(d, chat_id):
    """Fake agent that sends one message through the real `n1 send` handler, then answers SKIP."""
    async def resolve(chat):
        return chat

    async def get_entity(peer):
        return User(id=peer)
    d.mp.setattr(d, "resolve", resolve)
    d.client.get_entity = get_entity

    def run(p, c):
        assert asyncio.run(d.on_ipc({"cmd": "send", "chat": chat_id, "text": "hi"}))["ok"]
        return agent.AgentResult(True, "SKIP")
    return run


def test_skip_after_writing_here_sends_no_report(d, cfg):
    go(d, cfg, agent_writes_to(d, 222))
    assert d.client.sent == ["hi"] and [e[0] for e in terminal(d)] == ["task_ok"]


@pytest.mark.parametrize("wrote_elsewhere", [False, True])
def test_skip_without_writing_here_is_a_visible_failure(d, cfg, wrote_elsewhere):
    go(d, cfg, agent_writes_to(d, 333) if wrote_elsewhere else lambda p, c: agent.AgentResult(True, "SKIP"))
    assert [e[:2] for e in terminal(d)] == [("task_fail", "empty")]
    assert agent.failure_text("empty") in d.client.sent[-1] and "SKIP" not in d.client.sent[-1]


def test_cancel_emits_terminal_and_reraises(d, cfg):
    async def scenario():
        d.sem = asyncio.Semaphore(2)
        started = asyncio.Event()

        def slow(p, c):
            return agent.AgentResult(True, "x")

        async def fake_to_thread(f, *a):
            started.set()
            await asyncio.sleep(10)
        d.mp.setattr("n1.daemon.run_agent", slow)
        orig = asyncio.to_thread
        asyncio.to_thread = fake_to_thread
        try:
            t = asyncio.ensure_future(d.handle(event(), cfg, "task", None))
            await started.wait()
            t.cancel()
            with pytest.raises(asyncio.CancelledError):
                await t
        finally:
            asyncio.to_thread = orig
    asyncio.run(scenario())
    assert len(terminal(d)) == 1 and terminal(d)[0][0] == "task_fail"


def test_busy_counts_queued_and_running(d, cfg):
    async def scenario():
        d.sem = asyncio.Semaphore(2)
        gate = asyncio.Event()

        async def fake_to_thread(f, *a):
            await gate.wait()
            return agent.AgentResult(True, "x")
        d.mp.setattr("n1.daemon.run_agent", lambda p, c: None)
        orig = asyncio.to_thread
        asyncio.to_thread = fake_to_thread
        try:
            assert d.busy() is False
            t = d.submit(event(), cfg, "task", None)
            assert d.busy() is True  # accepted but not yet started
            await asyncio.sleep(0.05)
            assert d.busy() is True
            gate.set()
            await t
            await asyncio.sleep(0)
            assert d.busy() is False
        finally:
            asyncio.to_thread = orig
    asyncio.run(scenario())
