"""Pure trigger logic: does this message address the agent, and with what task?"""
from __future__ import annotations

import re

ADDRESS = r"(?:(?:эй|hey)[\s,!]+)?"
SEP = r"[\s,:!.—-]*"
# "Ном Тахирович, ..." addresses Takhir's agent, not mine: a short trigger followed by a patronymic is not a match.
PATRONYMIC = "ович|евич|овна|евна|ovich|evich|ovna|evna"
NOT_OTHERS = rf"(?!\s+\w+(?:{PATRONYMIC})\b)"


def _words(cfg: dict) -> str:
    own = [re.escape(cfg["agent_name"])] if cfg.get("agent_name") else []
    return "|".join(own + [rf"{re.escape(w)}\b{NOT_OTHERS}" for w in cfg["triggers"]])


def has_signature(text: str | None, cfg: dict) -> bool:
    """Loop guard: the agent's own replies carry the signature and never trigger a run."""
    return bool(text) and cfg["signature"] in text


def parse_task(text: str | None, cfg: dict) -> str | None:
    """'Ном, сделай X' -> 'сделай X'; None if the text does not start with a trigger."""
    if not text or has_signature(text, cfg):
        return None
    m = re.match(rf"\s*{ADDRESS}(?:{_words(cfg)})\b{SEP}(.+)", text, re.I | re.S)
    return m.group(1).strip() if m else None


def parse_voice_task(text: str | None, cfg: dict) -> str | None:
    """Transcript of the owner's voice. The address may come mid-speech, but must be
    vocative (comma / 'эй'), so talking *about* the assistant does not fire it."""
    if not text or has_signature(text, cfg):
        return None
    body = text.strip()
    w = _words(cfg)
    m = re.search(rf"(?:^|[\s,.:;!?])(?:(?:эй|hey)[\s,!]+(?:{w})\b|(?:{w})\s*(?:[,!:.]|$))", body, re.I)
    if not m:
        return None
    rest = body[m.end():].lstrip(" ,!:—-")
    while (nxt := parse_task(rest, cfg)):
        rest = nxt
    rest = rest.strip(" ,!:—-").strip()
    if body[:m.start()].strip():
        rest += "\n\nПолная расшифровка голосового:\n" + body
    return rest or body


def is_bare_trigger(text: str | None, cfg: dict) -> bool:
    return bool(text) and bool(re.fullmatch(rf"\s*{ADDRESS}(?:(?:{_words(cfg)})[\s,!.?]*)+", text, re.I))


def decide(m: dict, cfg: dict) -> str | None:
    """Return the task text for an OUTGOING message, or None.

    m keys: chat_id, text, voice_text (transcript or None), reply_text (text of the replied-to
    message or None), reply_mine (bool), reply_sender, prev_own_text (owner's previous text in chat).
    """
    chat_id = m["chat_id"]
    saved = chat_id == cfg["owner_id"]
    if not saved and chat_id not in cfg["allow_chats"]:
        return None
    text, voice = m.get("text"), m.get("voice_text")
    if has_signature(text, cfg) or has_signature(voice, cfg):
        return None
    if voice:
        task = parse_voice_task(voice, cfg)
        if task:
            return task
        return voice.strip() if saved and cfg["saved_mode"] == "all" else None
    if not text:
        return None
    if is_bare_trigger(text, cfg):
        if m.get("reply_text"):
            if m.get("reply_mine"):
                return m["reply_text"]
            return (f"Разберись с сообщением, на которое владелец ответил «{cfg['triggers'][0]}» "
                    f"(от {m.get('reply_sender') or '?'}): «{m['reply_text']}». Сделай, что нужно по нему, "
                    "исходя из контекста переписки — обычно ответить или выполнить просьбу.")
        return m.get("prev_own_text") or None
    task = parse_task(text, cfg)
    if task:
        return task
    if saved and cfg["saved_mode"] == "all":
        return text.strip()
    return None
