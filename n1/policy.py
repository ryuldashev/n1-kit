"""Which updates the owner accepts. Decided by this code from the owner's config, never by the model.

Per layer ("kit" = program and prompt, "skills" = shared skills): auto | ask | off. With "ask" a version is
installed only after the owner said yes to exactly that version; a newer one needs its own yes.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import config

LAYERS = {"kit": "программа и её инструкции", "skills": "общие навыки"}
MODES = {"auto": "ставлю сам", "ask": "спрашиваю тебя", "off": "не ставлю"}
REPLY = re.compile(r"\s*обновлени[ея][\s,:—-]+(да|нет)[\s.!]*", re.I)


def path() -> Path:
    return config.home() / "updates.json"


def _load() -> dict:
    try:
        return json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    path().parent.mkdir(parents=True, exist_ok=True)
    tmp = path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path())


def mode(layer: str) -> str:
    """A typo in the config must not turn into a silent install, so anything unknown means "ask"."""
    updates = config.load_config()["updates"]
    m = updates.get(layer, "auto") if isinstance(updates, dict) else "ask"
    return m if m in MODES else "ask"


def set_mode(layer: str, m: str) -> None:
    if layer not in LAYERS or m not in MODES:
        raise ValueError(f"что: {' | '.join(LAYERS)}; как: {' | '.join(MODES)}")
    p = config.config_path()
    raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    old = raw.get("updates")
    raw["updates"] = {**(old if isinstance(old, dict) else {}), layer: m}
    config.save_config(raw)


def gate(layer: str, sha: str) -> str:
    """'go' | 'off' | 'waiting' | 'declined' for this exact version."""
    m = mode(layer)
    if m != "ask":
        return "go" if m == "auto" else "off"
    data = _load()
    st = data.setdefault(layer, {})
    if st.get("accepted") == sha:
        return "go"
    if st.get("declined") == sha:
        return "declined"
    if st.get("offered") != sha:
        st["offered"] = sha
        _save(data)
    return "waiting"


def questions() -> list[tuple[str, str]]:
    """Versions waiting for an answer that the owner has not been asked about yet."""
    return [(k, st["offered"]) for k, st in _load().items()
            if st.get("offered") and st["offered"] not in (st.get("asked"), st.get("accepted"), st.get("declined"))
            and mode(k) == "ask"]


def mark_asked(layer: str, sha: str) -> None:
    data = _load()
    data.setdefault(layer, {})["asked"] = sha
    _save(data)


def question_text(layer: str, sha: str, current: str = "") -> str:
    from .update import REPO
    link = f"\nЧто изменилось: https://github.com/{REPO}/compare/{current}...{sha}" if layer == "kit" and current else ""
    return (f"Вышло обновление: {LAYERS[layer]} (версия {sha[:8]}).{link}\n\n"
            f"Поставить? Ответь здесь: «обновление да» или «обновление нет».")


def parse_reply(text: str | None) -> bool | None:
    m = REPLY.fullmatch(text or "")
    return None if not m else m.group(1).lower() == "да"


def answer(yes: bool) -> list[str]:
    """Apply the owner's yes/no to the versions they were shown. Returns the layers it applied to."""
    data, done = _load(), []
    for layer, st in data.items():
        sha = st.get("asked")
        if sha and sha not in (st.get("accepted"), st.get("declined")):
            st["accepted" if yes else "declined"] = sha
            done.append(layer)
    if done:
        _save(data)
    return done


def answer_text(yes: bool, done: list[str]) -> str:
    if not done:
        return "Сейчас нет обновлений, которые ждут ответа."
    what = ", ".join(LAYERS[x] for x in done)
    return f"Принял: {what}. Поставлю в течение 20 минут." if yes else f"Не ставлю: {what}. О следующей версии спрошу снова."
