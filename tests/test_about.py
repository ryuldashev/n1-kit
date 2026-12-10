import pytest

from n1 import about, peer
from n1.bot import REPLY_LIMIT
from n1.prompt import build_prompt

from test_bot import env, message, steps, updates  # noqa: F401


@pytest.mark.parametrize("text", ["/start", "/start abc", "/help", "Кто ты?", "а кто ты такой", "Ном, что ты умеешь?", "как с тобой быть", "помощь"])
def test_the_bot_introduces_itself_without_the_llm(env, text):  # noqa: F811
    env.polls = [updates(message(text))]
    steps(env)
    assert env.prompts == [] and len(env.sent) == 1
    assert "Ном Алишерович" in env.sent[0][1] and "n1 pause" in env.sent[0][1]


@pytest.mark.parametrize("text", ["кто ты такой по мнению Али", "помощь нужна с отчётом", "что ты умеешь делать в Excel, покажи", "/started"])
def test_a_real_task_still_goes_to_the_agent(env, text):  # noqa: F811
    env.polls = [updates(message(text))]
    steps(env)
    assert len(env.prompts) == 1


def test_intro_fits_one_message_and_names_the_alpha_access_only_when_it_exists(cfg, monkeypatch):
    for active in (True, False):
        monkeypatch.setattr(peer, "alpha_active", lambda active=active: active)
        text = about.intro(cfg)
        assert len(text) < REPLY_LIMIT and ("разработчик N1" in text) is active


def test_prompt_tells_the_agent_who_it_is(cfg):
    p = build_prompt(cfg, {"chat_id": 222, "msg_id": 5, "task": "кто ты"}, "Алия")
    assert about.facts(cfg) in p and p.index("О тебе самом") < p.index("<data kind")
