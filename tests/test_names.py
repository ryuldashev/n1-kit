import asyncio
import json

import pytest

from n1 import cli, config, peer
from n1.triggers import decide, is_bare_trigger, parse_task, parse_voice_task
from tests.test_peer import GUEST, d, event  # noqa: F401 - fixture


@pytest.fixture
def named(cfg):
    cfg["agent_name"] = "Ном Русланович"
    return cfg


def test_own_full_name_and_short_name_work(named):
    assert parse_task("Ном Русланович, найди рейс", named) == "найди рейс"
    assert parse_task("ном, найди рейс", named) == "найди рейс"
    assert parse_voice_task("Слушай, Ном Русланович, найди рейс", named).startswith("найди рейс")
    assert is_bare_trigger("Ном Русланович!", named)


def test_someone_elses_agent_is_not_me(named):
    for text in ("Ном Тахирович, как здоровье?", "эй ном Тахирович как ты", "Ном Эльбекович", "Nom Tahirovich, hi"):
        assert parse_task(text, named) is None
        assert parse_voice_task(text, named) is None
        assert not is_bare_trigger(text, named)
        assert decide({"chat_id": 222, "text": text}, named) is None


def test_words_that_only_look_similar_still_work(named):
    assert parse_task("Ном купи кирпич", named) == "купи кирпич"


def test_signature_uses_the_name_and_keeps_the_loop_marker(cfg):
    config.save_config({"owner_name": "Тахир", "agent_name": "Ном Тахирович"})
    s = config.load_config()["signature"]
    assert s == "— ассистент Ном Тахирович" and peer.AGENT_SIGNATURE in s


def test_name_command_stores_name_and_drops_stale_signature(cfg, capsys):
    config.save_config({"owner_name": "Тахир", "signature": "— ассистент Тахир"})
    cli.main(["name", "Ном Тахирович"])
    raw = json.loads(config.config_path().read_text(encoding="utf-8"))
    assert raw["agent_name"] == "Ном Тахирович" and "signature" not in raw
    cli.main(["name"])
    assert "Ном Тахирович" in capsys.readouterr().out


def test_name_command_takes_uzbek_apostrophes(cfg):
    config.save_config({"owner_name": "Oʻktam"})
    for name in ("Nom Oʻktamovich", "Nom O'ktamovich"):
        cli.main(["name", name])
        assert config.load_config()["agent_name"] == name


def test_name_command_rejects_junk(cfg):
    config.save_config({"owner_name": "Тахир"})
    for bad in ("Ном\nТахирович", "x" * 80, "Ном, Тахирович", " "):
        with pytest.raises(SystemExit):
            cli.main(["name", bad])


def group(dm, text, chat=222, sender=GUEST):
    ev = event(text, sender=sender, private=False)
    ev.chat_id = chat
    asyncio.run(dm.on_incoming(ev))
    return [s for s in dm.client.sent if s[0] != "me"]


def test_group_answers_only_to_full_name(d, cfg):  # noqa: F811
    cfg["agent_name"] = "Ном Тахирович"
    assert group(d, "Мон, какая версия?") == []
    assert group(d, "Ном, какая версия?") == []
    assert group(d, "Ном Русланович, какая версия?") == []
    sent = group(d, "Ном Тахирович, какая версия?")
    assert len(sent) == 1 and sent[0][0] == 222 and "версия" in sent[0][1]


def test_group_needs_allowed_chat_trust_and_a_name(d, cfg):  # noqa: F811
    cfg["agent_name"] = "Ном Тахирович"
    assert group(d, "Ном Тахирович, какая версия?", chat=333) == []
    assert group(d, "Ном Тахирович, какая версия?", sender=777) == []
    cfg["agent_name"], cfg["agent_name_default"] = "", True
    assert group(d, "Ном Тахирович, какая версия?") == []


def test_group_ignores_another_agents_reply(d, cfg):  # noqa: F811
    cfg["agent_name"] = "Ном Тахирович"
    assert group(d, "Ном Тахирович, какая версия?\n\n— ассистент Ном Русланович") == []


@pytest.mark.parametrize("owner,name", [
    ("Тахир", "Ном Тахирович"), ("Руслан Юлдашев", "Ном Русланович"), ("Сергей", "Ном Сергеевич"),
    ("Игорь", "Ном Игоревич"), ("Takhir", "Nom Takhirovich"), ("Мадина", ""), ("", ""), ("Soultano", "")])
def test_default_name_comes_from_the_owner(cfg, owner, name):
    config.save_config({"owner_name": owner})
    assert config.load_config()["agent_name"] == name


def test_default_name_is_not_written_and_the_owner_name_wins(cfg):
    config.save_config({"owner_name": "Тахир", "agent_name": "Зафар"})
    assert config.load_config()["agent_name"] == "Зафар"


def test_private_call_works_before_the_owner_names_the_agent(cfg):
    for owner in ("Takhir", "Soultano", "Тахир"):
        config.save_config({"owner_name": owner})
        c = config.load_config()
        assert peer.parse("Ном Тахирович, как здоровье?", c) == "как здоровье?"
        assert peer.parse("Ном, как здоровье?", c) is None and peer.parse("Мон, как здоровье?", c) is None
    config.save_config({"owner_name": "Тахир", "agent_name": "Ном Тахирович"})
    assert peer.parse("Ном Русланович, как здоровье?", config.load_config()) is None
