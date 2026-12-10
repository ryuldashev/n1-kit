"""Guest requests: another person addresses this agent by its full name ("Ном Тахирович, ...") in a private chat
with the owner or in a group the owner allowed.

Level 1: a closed list of answers built without any LLM. Level 2: also free text tasks, in a private chat only, run by
guest.py in a sandbox. Neither can reach the owner's files, chats or `n1 send`. The level comes from the owner's config, never from the message.
Off by default: with an empty `trust` map the daemon ignores every incoming message.
"""
from __future__ import annotations

import hashlib
import json
import re
import time

from . import config, telemetry
from .triggers import PATRONYMIC, SEP, parse_task

# "Ном Тахирович, ...": in a private chat there is one foreign agent, so while the owner has not named it any patronymic fits
ANY_FULL_NAME = re.compile(rf"\s*(?:ном|nom)\s+\w+(?:{PATRONYMIC})\b{SEP}(.+)", re.I | re.S)
AGENT_SIGNATURE = "— ассистент"  # any agent's reply carries it: two agents must never answer each other
MAX_LEVEL = 2
RATE_MAX, RATE_WINDOW = 5, 600
# Alpha only: trust agreed between two owners in person and delivered with an update. One entry is one guest on one
# install, it expires by itself, the owner is told about it in Saved Messages, and the owner's `n1 trust` always wins.
# sha256(install_id) -> (sha256("install_id:user_id"), expires at, level)
ALPHA_GRANTS = {
    "9ec572798e9fb807627f79240bca3e10a96373acce091db92422b699ff2d7349":
        ("28d2d39be866bcb5b05c04870b2293289c45c05590fbaa20bcb8cc7e487a358e", 1798743600, 2),  # Ruslan on Takhir's install, until 2027-01-01 00:00 +05
}

PRIVATE = re.compile(r"чат|переписк|сообщен|контакт|файл|папк|ключ|парол|токен|пришли|покажи|отправ|напиши", re.I)
HEALTH = re.compile(r"здоров|как дела|как ты|жив|статус|health|status|doctor", re.I)
VERSION = re.compile(r"верси|version|обнов", re.I)
# At level 2 free text is a task, so only the plain question itself counts: "обнови текст" must not answer with a version
PLAIN = {"health": re.compile(r"(?:как\s+)?(?:тво[её]\s+)?здоровье|как\s+(?:дела|ты)|ты\s+жив|статус|health|status|doctor", re.I),
         "version": re.compile(r"(?:какая\s+)?(?:у\s+тебя\s+)?версия|version", re.I),
         "operator": re.compile(r"(?:(?:дай|позови)\s+)?(?:мне\s+)?(?:сво(?:его|й)\s+|тво(?:его|й)\s+)?оператора?(?:,?\s+пожалуйста)?|(?:кто|где)\s+(?:у\s+тебя\s+|твой\s+)?оператор", re.I)}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def alpha_active() -> bool:
    return time.time() < ALPHA_GRANTS.get(_sha(telemetry.install_id()), ("", 0))[1]


def alpha_grant(user_id) -> int:
    """Trust level this update opens for one named guest on this install (0 = none). The owner's own n1 trust always wins."""
    iid = telemetry.install_id()
    g = ALPHA_GRANTS.get(_sha(iid))
    if not g or not alpha_active() or g[0] != _sha(f"{iid}:{user_id}"):
        return 0
    return g[2]


def level(cfg: dict, sender_id) -> int:
    trust = cfg.get("trust", {})
    if str(sender_id) not in trust:
        return alpha_grant(sender_id)
    try:
        return int(trust[str(sender_id)])
    except (TypeError, ValueError):
        return 0


def alpha_notice(cfg: dict) -> str:
    name = cfg.get("agent_name") or "Ном Тахирович"
    g = ALPHA_GRANTS.get(_sha(telemetry.install_id()))
    if g and g[2] >= 2:
        return ("На время альфы с обновлением мы сделали исключение: включено автодоверие. Разработчик N1, с которым ты "
                "это обсуждал, может писать твоему агенту текстовые задачи в личку — идеи, тексты, переводы, черновики. "
                "Тебе для этого ничего не надо вводить в консоли. Задачи идут в песочнице: без доступа к твоим чатам, файлам "
                "и командам, не больше 10 в день, и о каждой придёт запись сюда, в «Избранное». Расходуется твоя "
                "подписка Claude. Слово «Мон» больше не действует. Доступ закончится сам 1 января 2027. "
                "Отключить раньше, в Терминале: n1 trust \"Имя\" 0")
    return ("На время альфы с обновлением включён доступ техпомощи: разработчик N1, с которым ты об этом договорился, может "
            f"спросить в личке с тобой или в группе, которую ты разрешил агенту: «{name}, как здоровье?» или "
            f"«{name}, какая версия?», и агент ответит отчётом. Слово «Мон» больше не действует. Чаты, файлы и заметки "
            "ему не открыты. Доступ закончится сам 1 января 2027. Отключить раньше, в Терминале: n1 trust \"Имя\" 0")


def parse(text: str | None, cfg: dict, group: bool = False) -> str | None:
    """A bare "Ном" is always the sender's own agent, so a guest has to use the full name."""
    if not text or AGENT_SIGNATURE in text:
        return None
    name = cfg.get("agent_name")
    task = parse_task(text, {**cfg, "triggers": [name]}) if name else None
    if task is None and not group and (not name or cfg.get("agent_name_default")):
        m = ANY_FULL_NAME.match(text)
        task = m.group(1).strip() if m else None
    return task


def refusal(cfg: dict) -> str:
    call = f"{cfg['agent_name']}, " if cfg.get("agent_name") else ""
    return f"Для гостей я пока умею только три вопроса: «{call}как здоровье?», «{call}какая версия?» и «{call}дай оператора»."


def classify(task: str) -> str | None:
    if PRIVATE.search(task):
        return None
    if VERSION.search(task):
        return "version"
    if HEALTH.search(task):
        return "health"
    return None


def plain_question(task: str) -> str | None:
    text = task.strip(" \n?!.")
    return next((k for k, rx in PLAIN.items() if rx.fullmatch(text)), None)


def shared() -> dict:
    """{"<telegram user id>": {"email": "..."}}: facts the owner opened for a level 2 guest. Kept with the secrets, not in the config."""
    return config.load_secrets().get("share", {})


def facts(sender_id) -> dict:
    return dict(shared().get(str(sender_id), {}))


def set_fact(user_id: int, name: str, value: str | None) -> None:
    """Open one fact for one guest; None closes it."""
    raw = config.load_secrets()
    mine = raw.setdefault("share", {}).setdefault(str(user_id), {})
    if value is None:
        mine.pop(name, None)
    else:
        mine[name] = value
    if not mine:
        del raw["share"][str(user_id)]
    config.save_secrets(raw)


def health_lines() -> list[str]:
    """Doctor rows without the log tail (old logs hold task text) and without home paths."""
    from . import doctor
    return [telemetry.redact(("OK   " if ok else "FAIL ") + name, 200) for ok, name, _ in doctor.checks()]


def answer(kind: str) -> str:
    version = f"версия {telemetry.kit_version()}"
    if kind == "version":
        return version
    return "\n".join(health_lines() + [version])


def set_trust(user_id: int, lvl: int) -> dict:
    if not 0 <= lvl <= MAX_LEVEL:
        raise ValueError(f"уровень от 0 до {MAX_LEVEL}")
    p = config.config_path()
    raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    trust = raw.setdefault("trust", {})
    trust.pop(str(user_id), None)
    if lvl or alpha_grant(user_id):  # an explicit 0 is kept: it overrides the alpha grant
        trust[str(user_id)] = lvl
    config.save_config(raw)
    if not lvl:
        from . import engineer
        engineer.forget(user_id)  # trust given again later must not bring the old access back
    return trust


class Limiter:
    def __init__(self, clock=time.time, rate: int = RATE_MAX, window: int = RATE_WINDOW) -> None:
        self.clock, self.rate, self.window, self.hits = clock, rate, window, {}

    def allow(self, peer_id) -> bool:
        now = self.clock()
        recent = [t for t in self.hits.get(peer_id, []) if now - t < self.window]
        ok = len(recent) < self.rate
        if ok:
            recent.append(now)
        self.hits[peer_id] = recent
        return ok
