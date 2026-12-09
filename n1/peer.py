"""Guest requests: another person addresses this agent: "Мон, ..." in a private chat with the owner, or by its
full name ("Ном Тахирович, ...") in a group the owner allowed.

Level 1 only: a closed list of answers built without the LLM agent, so a guest can never reach the
owner's files, chats or `n1 send`. The level comes from the owner's config, never from the message.
Off by default: with an empty `trust` map the daemon ignores every incoming message.
"""
from __future__ import annotations

import hashlib
import json
import re
import time

from . import config, telemetry
from .triggers import parse_task

WORDS = ["мон", "mon"]
AGENT_SIGNATURE = "— ассистент"  # any agent's reply carries it: two agents must never answer each other
MAX_LEVEL = 1
RATE_MAX, RATE_WINDOW = 5, 600
# Alpha only: trust agreed between two owners in person and delivered with an update. One entry is one guest on one
# install, it expires by itself, the owner is told about it in Saved Messages, and the owner's `n1 trust` always wins.
# sha256(install_id) -> (sha256("install_id:user_id"), expires at)
ALPHA_GRANTS = {
    "9ec572798e9fb807627f79240bca3e10a96373acce091db92422b699ff2d7349":
        ("28d2d39be866bcb5b05c04870b2293289c45c05590fbaa20bcb8cc7e487a358e", 1798743600),  # until 2027-01-01 00:00 +05
}
ALPHA_NOTICE = ("На время альфы с этим обновлением включён доступ техпомощи: разработчик N1, с которым ты об этом "
                "договорился, может написать тебе в личку «Мон, как здоровье?» или «Мон, какая версия?», и агент ответит "
                "отчётом. Чаты, файлы и заметки ему не открыты. Доступ закончится сам 1 января 2027. "
                "Отключить раньше, в Терминале: n1 trust \"Имя\" 0")

PRIVATE = re.compile(r"чат|переписк|сообщен|контакт|файл|папк|ключ|парол|токен|пришли|покажи|отправ|напиши", re.I)
HEALTH = re.compile(r"здоров|как дела|как ты|жив|статус|health|status|doctor", re.I)
VERSION = re.compile(r"верси|version|обнов", re.I)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def alpha_active() -> bool:
    return time.time() < ALPHA_GRANTS.get(_sha(telemetry.install_id()), ("", 0))[1]


def alpha_grant(user_id) -> bool:
    iid = telemetry.install_id()
    return alpha_active() and ALPHA_GRANTS[_sha(iid)][0] == _sha(f"{iid}:{user_id}")


def level(cfg: dict, sender_id) -> int:
    trust = cfg.get("trust", {})
    if str(sender_id) not in trust:
        return 1 if alpha_grant(sender_id) else 0
    try:
        return int(trust[str(sender_id)])
    except (TypeError, ValueError):
        return 0


def parse(text: str | None, cfg: dict, group: bool = False) -> str | None:
    """In a group several agents hear the same message, so only the full name counts there."""
    if not text or AGENT_SIGNATURE in text or (group and not cfg.get("agent_name")):
        return None
    return parse_task(text, {**cfg, "triggers": [cfg["agent_name"]] if group else WORDS})


def refusal(cfg: dict) -> str:
    name = cfg.get("agent_name") or "Мон"
    return f"Для гостей я пока умею только два вопроса: «{name}, как здоровье?» и «{name}, какая версия?»."


def classify(task: str) -> str | None:
    if PRIVATE.search(task):
        return None
    if VERSION.search(task):
        return "version"
    if HEALTH.search(task):
        return "health"
    return None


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
        raise ValueError(f"уровень 0 или {MAX_LEVEL}")
    p = config.config_path()
    raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    trust = raw.setdefault("trust", {})
    trust.pop(str(user_id), None)
    if lvl or alpha_grant(user_id):  # an explicit 0 is kept: it overrides the alpha grant
        trust[str(user_id)] = lvl
    config.save_config(raw)
    return trust


class Limiter:
    def __init__(self, clock=time.time) -> None:
        self.clock, self.hits = clock, {}

    def allow(self, peer_id) -> bool:
        now = self.clock()
        recent = [t for t in self.hits.get(peer_id, []) if now - t < RATE_WINDOW]
        ok = len(recent) < RATE_MAX
        if ok:
            recent.append(now)
        self.hits[peer_id] = recent
        return ok
