from n1.triggers import decide, is_bare_trigger, parse_task, parse_voice_task


def msg(**kw):
    base = {"chat_id": 222, "text": None, "voice_text": None}
    base.update(kw)
    return base


def test_text_trigger(cfg):
    assert parse_task("Ном, найди рейсы", cfg) == "найди рейсы"
    assert parse_task("эй, N1: сделай сводку", cfg) == "сделай сводку"
    assert parse_task("Номер телефона", cfg) is None  # word boundary
    assert parse_task("привет", cfg) is None


def test_voice_vocative_only(cfg):
    assert parse_voice_task("идея такая: эй, Ном, посчитай расходы", cfg).startswith("посчитай расходы")
    assert "Полная расшифровка" in parse_voice_task("идея такая: эй, Ном, посчитай расходы", cfg)
    assert parse_voice_task("Ном, напомни про встречу", cfg) == "напомни про встречу"
    assert parse_voice_task("я думаю про ном как идею", cfg) is None  # talk *about*, not to


def test_bare_trigger_on_reply(cfg):
    assert is_bare_trigger("Ном", cfg) and is_bare_trigger(" ном! ", cfg) and not is_bare_trigger("ном, привет", cfg)
    t = decide(msg(text="Ном", reply_text="Когда встреча?", reply_mine=False, reply_sender="Алия"), cfg)
    assert "Когда встреча?" in t and "Алия" in t
    assert decide(msg(text="Ном", reply_text="найди отель", reply_mine=True), cfg) == "найди отель"
    assert decide(msg(text="Ном", prev_own_text="составь план"), cfg) == "составь план"


def test_chat_must_be_allowed(cfg):
    assert decide(msg(chat_id=999, text="Ном, привет"), cfg) is None
    assert decide(msg(chat_id=222, text="Ном, привет"), cfg) == "привет"


def test_saved_messages(cfg):
    assert decide(msg(chat_id=111, text="купи молоко"), cfg) == "купи молоко"  # saved_mode=all
    assert decide(msg(chat_id=111, voice_text="закажи такси"), cfg) == "закажи такси"
    cfg["saved_mode"] = "trigger"
    assert decide(msg(chat_id=111, text="купи молоко"), cfg) is None
    assert decide(msg(chat_id=111, text="Ном, купи молоко"), cfg) == "купи молоко"


def test_loop_guard(cfg):
    reply = "Готово, рейс найден.\n\n" + cfg["signature"]
    assert parse_task("Ном, " + reply, cfg) is None
    assert parse_voice_task("Ном, " + reply, cfg) is None
    assert decide(msg(chat_id=111, text=reply), cfg) is None  # Saved, mode=all
    assert decide(msg(chat_id=222, text="Ном\n" + cfg["signature"]), cfg) is None
    assert decide(msg(chat_id=111, voice_text=reply), cfg) is None
