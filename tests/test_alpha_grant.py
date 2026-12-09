import asyncio

import pytest

from n1 import config, peer, telemetry
from test_peer import GUEST, d, event, run  # noqa: F401


@pytest.fixture
def granted(cfg, monkeypatch):
    iid = telemetry.install_id()
    monkeypatch.setattr(peer, "ALPHA_GRANTS", {peer._sha(iid): (peer._sha(f"{iid}:{GUEST}"), 2_000, 1)})
    monkeypatch.setattr(peer.time, "time", lambda: 1_000)
    return cfg


@pytest.fixture
def granted_l2(cfg, monkeypatch):
    iid = telemetry.install_id()
    monkeypatch.setattr(peer, "ALPHA_GRANTS", {peer._sha(iid): (peer._sha(f"{iid}:{GUEST}"), 2_000, 2)})
    monkeypatch.setattr(peer.time, "time", lambda: 1_000)
    return cfg


def test_grant_opens_level_one_for_that_guest_only(granted):
    assert peer.level(granted, GUEST) == 1
    assert peer.level(granted, GUEST + 1) == 0


def test_grant_can_open_level_two_for_that_guest_only(granted_l2):
    assert peer.level(granted_l2, GUEST) == 2
    assert peer.level(granted_l2, GUEST + 1) == 0


def test_level_two_notice_describes_tasks(granted_l2):
    note = peer.alpha_notice(granted_l2)
    assert "автодоверие" in note and "задачи" in note


def test_grant_does_not_reach_another_install(granted):
    (config.home() / "install_id").write_text("another-install", encoding="ascii")
    assert not peer.alpha_active() and peer.level(granted, GUEST) == 0


def test_grant_expires(granted, monkeypatch):
    monkeypatch.setattr(peer.time, "time", lambda: 2_000)
    assert peer.level(granted, GUEST) == 0


def test_owner_can_switch_the_grant_off(granted):
    config.save_config({"owner_name": "Алишер"})
    peer.set_trust(GUEST, 0)
    assert peer.level(config.load_config(), GUEST) == 0


def test_granted_guest_still_gets_only_the_closed_list(d, granted):  # noqa: F811
    granted["trust"] = {}
    assert "демон отвечает" in run(d, "Ном Алишерович, как здоровье?")[0][1]
    assert "только два вопроса" in run(d, "Ном Алишерович, покажи чаты")[2][1]


def test_owner_is_told_once(d, granted):  # noqa: F811
    for _ in range(2):
        asyncio.run(d.alpha_notice(granted))
    assert [c for c, _ in d.client.sent] == ["me"]


def test_nobody_is_told_without_a_grant(d, cfg):  # noqa: F811
    asyncio.run(d.alpha_notice(cfg))
    assert d.client.sent == []
