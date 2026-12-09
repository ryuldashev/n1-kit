import asyncio
import hashlib
import json
from types import SimpleNamespace

import pytest

from n1 import config, policy, skills, update
from n1.daemon import Daemon
from tests.test_skills import bundle, fake


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    monkeypatch.setenv("N1_NO_TELEMETRY", "1")
    monkeypatch.delenv("N1_NO_AUTOUPDATE", raising=False)
    return tmp_path


def check(sha, built):
    def build(s):
        built.append(s)
        return "src", "venv.new"
    return update.check_and_update(fetch=lambda: sha, current=lambda: "old", build_fn=build,
                                   smoke_fn=lambda v: (True, ""), apply_fn=lambda *a: None)


def test_default_is_auto(home):
    built = []
    assert check("a1", built) == "scheduled" and built == ["a1"] and policy.questions() == []


def test_off_never_builds(home):
    policy.set_mode("kit", "off")
    built = []
    assert check("a1", built) == "off" and built == [] and policy.questions() == []


def test_unknown_mode_asks_instead_of_installing(home):
    config.save_config({"updates": {"kit": "авто"}})
    assert check("a1", []) == "waiting"


def test_broken_updates_value_asks(home):
    config.save_config({"updates": "off"})
    assert check("a1", []) == "waiting"


def test_set_mode_rejects_unknown(home):
    with pytest.raises(ValueError):
        policy.set_mode("kit", "maybe")
    with pytest.raises(ValueError):
        policy.set_mode("context", "ask")


def test_ask_waits_then_installs_only_the_accepted_version(home):
    policy.set_mode("kit", "ask")
    built = []
    assert check("a1", built) == "waiting" and built == []
    assert policy.questions() == [("kit", "a1")]
    policy.mark_asked("kit", "a1")
    assert check("a1", built) == "waiting" and policy.questions() == []  # asked once, not every 20 minutes
    assert policy.answer(True) == ["kit"]
    assert check("b2", built) == "waiting" and built == []  # a newer version needs its own yes
    assert policy.questions() == [("kit", "b2")]


def test_accepted_version_installs_and_declined_stays_out(home):
    policy.set_mode("kit", "ask")
    built = []
    check("a1", built)
    policy.mark_asked("kit", "a1")
    policy.answer(False)
    assert check("a1", built) == "declined" and built == [] and policy.questions() == []
    check("b2", built)
    policy.mark_asked("kit", "b2")
    policy.answer(True)
    assert check("b2", built) == "scheduled" and built == ["b2"]


def test_yes_covers_only_what_the_owner_was_shown(home):
    policy.set_mode("kit", "ask")
    check("a1", [])
    assert policy.answer(True) == []


def test_build_downloads_the_exact_version(home, monkeypatch):
    seen = []

    def urlopen(url, timeout=0):
        seen.append(url)
        raise OSError
    monkeypatch.setattr(update.urllib.request, "urlopen", urlopen)
    with pytest.raises(OSError):
        update.build("a" * 40)
    assert seen == [f"https://github.com/{update.REPO}/archive/{'a' * 40}.zip"]


def test_skills_follow_the_owner_policy(home, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    blob = bundle({"hello/SKILL.md": "hi"})
    m, a, calls = fake(blob)
    policy.set_mode("skills", "off")
    assert skills.sync(ws, m, a) == "off" and calls == []
    policy.set_mode("skills", "ask")
    assert skills.sync(ws, m, a) == "waiting" and "archive" not in calls
    policy.mark_asked("skills", hashlib.sha256(blob).hexdigest())
    policy.answer(True)
    assert skills.sync(ws, m, a) == "synced"


class FakeClient:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat, text, reply_to=None):
        self.sent.append((chat, text))
        return SimpleNamespace(id=900 + len(self.sent))


def daemon(cfg):
    config.save_config({**cfg, "updates": {"kit": "ask"}})
    d = Daemon()
    d.client, d.me = FakeClient(), SimpleNamespace(id=111)
    d.submit = lambda *a: pytest.fail("an answer about updates must not start the LLM agent")
    return d


def say(d, text, chat=111):
    msg = SimpleNamespace(id=5, text=text, voice=None, audio=None, reply_to_msg_id=None)
    asyncio.run(d.on_message(SimpleNamespace(message=msg, chat_id=chat)))


def test_daemon_asks_once_and_takes_the_answer_without_llm(home, cfg):
    d = daemon(cfg)
    check("a1", [])
    asyncio.run(d.ask_updates())
    asyncio.run(d.ask_updates())
    assert len(d.client.sent) == 1 and d.client.sent[0][0] == "me" and cfg["signature"] in d.client.sent[0][1]
    say(d, "Обновление да")
    assert json.loads(policy.path().read_text())["kit"]["accepted"] == "a1" and len(d.client.sent) == 2


def test_two_loops_ask_once_and_a_failed_send_is_retried(home, cfg):
    d = daemon(cfg)
    check("a1", [])
    send = d.client.send_message

    async def broken(*a, **k):
        raise OSError
    d.client.send_message = broken
    asyncio.run(d.ask_updates())

    async def slow(*a, **k):
        await asyncio.sleep(0)
        return await send(*a, **k)
    d.client.send_message = slow

    async def both():
        await asyncio.gather(d.ask_updates(), d.ask_updates())
    asyncio.run(both())
    assert len(d.client.sent) == 1


def test_answer_counts_only_in_saved_messages(home, cfg):
    d = daemon(cfg)
    d.client.get_messages = lambda *a, **k: asyncio.sleep(0, [])
    check("a1", [])
    asyncio.run(d.ask_updates())
    say(d, "обновление да", chat=222)
    assert "accepted" not in json.loads(policy.path().read_text())["kit"]
