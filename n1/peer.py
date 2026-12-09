"""Guest requests: another person addresses this agent: "Мон, ..." in a private chat with the owner, or by its
full name ("Ном Тахирович, ...") in a group the owner allowed.

Level 1 only: a closed list of answers built without the LLM agent, so a guest can never reach the
owner's files, chats or `n1 send`. The level comes from the owner's config, never from the message.
Off by default: with an empty `trust` map the daemon ignores every incoming message.
"""
from __future__ import annotations

import json
import re
import time

from . import config, telemetry
from .triggers import parse_task

WORDS = ["мон", "mon"]
AGENT_SIGNATURE = "— ассистент"  # any agent's reply carries it: two agents must never answer each other
MAX_LEVEL = 1
RATE_MAX, RATE_WINDOW = 5, 600

PRIVATE = re.compile(r"чат|переписк|сообщен|контакт|файл|папк|ключ|парол|токен|пришли|покажи|отправ|напиши", re.I)
HEALTH = re.compile(r"здоров|как дела|как ты|жив|статус|health|status|doctor", re.I)
VERSION = re.compile(r"верси|version|обнов", re.I)


def level(cfg: dict, sender_id) -> int:
    try:
        return int(cfg.get("trust", {}).get(str(sender_id), 0))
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
    if lvl:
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
