"""Anonymous install/health events -> https://n1.marshub.uz/t. Fire-and-forget: never blocks, never raises.

Sent: random install_id, os, os_version, arch, python_version, kit_version, event, step, redacted error tail,
durations. Never sent: message text, phones, tokens, names, paths with user names.
Opt out: N1_NO_TELEMETRY=1.
"""
from __future__ import annotations

import getpass
import json
import os
import platform
import re
import sys
import threading
import urllib.request
import uuid
from pathlib import Path

from . import __version__, config

ENDPOINT = os.environ.get("N1_TELEMETRY_URL", "https://n1.marshub.uz/t")
EVENTS = {"install_start", "step_ok", "step_fail", "install_done", "daemon_start", "daemon_crash",
          "daemon_alive", "task_start", "task_ok", "task_fail", "update_check", "update_ok", "skills_sync",
          "peer_task_ok", "peer_task_refused"}
DISCLOSURE = ("Анонимная статистика установки (случайный номер, система, версия, шаг и ошибка без личных данных) "
              "уходит на n1.marshub.uz. Переписка и тексты не отправляются. Отключить: N1_NO_TELEMETRY=1.")


def disabled() -> bool:
    return os.environ.get("N1_NO_TELEMETRY") == "1"


def redact(text: str, limit: int = 600) -> str:
    """Strip anything personal from an error tail: phones, tokens, emails, user names, home paths."""
    from .report import redact as base
    text = base(text or "")
    names = {n for n in (_username(), Path.home().name) if n and len(n) > 1}
    text = text.replace(str(Path.home()), "~")
    for n in names:
        text = re.sub(re.escape(n), "<user>", text, flags=re.I)
    text = re.sub(r"(?i)([a-z]:\\users\\)[^\\\s]+", r"\1<user>", text)
    text = re.sub(r"(/(?:Users|home)/)[^/\s]+", r"\1<user>", text)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "<email>", text)
    text = re.sub(r"\b\d{7,}\b", "<num>", text)
    return text[-limit:]


def _username() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return ""


def install_id() -> str:
    p = config.home() / "install_id"
    try:
        v = p.read_text(encoding="ascii").strip()
        if v:
            return v
    except OSError:
        pass
    v = str(uuid.uuid4())
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v, encoding="ascii")
    except OSError:
        pass
    return v


def kit_version() -> str:
    state = config.home() / "release.json"
    try:
        sha = json.loads(state.read_text(encoding="utf-8")).get("sha", "")[:8]
        return f"{__version__}+{sha}" if sha else __version__
    except (OSError, ValueError):
        return __version__


def build(event: str, step: str = "", error: str = "", **extra) -> dict:
    d = {"install_id": install_id(), "os": platform.system().lower(), "os_version": platform.release(),
         "arch": platform.machine(), "python_version": platform.python_version(), "kit_version": kit_version(),
         "event": event, "step": step, "error_tail": redact(error)}
    for k in ("duration_ms",):
        if k in extra:
            d[k] = int(extra[k])
    return d


def _post(payload: dict) -> None:
    try:
        req = urllib.request.Request(ENDPOINT, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=3).read(64)
    except Exception:  # noqa: BLE001 - telemetry must never matter
        pass


def send(event: str, step: str = "", error: str = "", block: bool = False, **extra) -> None:
    try:
        if disabled():
            return
        t = threading.Thread(target=_post, args=(build(event, step, error, **extra),), daemon=True)
        t.start()
        if block:
            t.join(3.5)
    except Exception:  # noqa: BLE001
        pass
