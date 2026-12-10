"""`n1 report`: one plain-text health report (doctor + log tail) the user can forward to support."""
from __future__ import annotations

import platform
import re
import socket
import time

from . import config

SECRET = [
    (re.compile(r"(?<!\d)\d{6,12}:[A-Za-z0-9_-]{30,}\b"), "<bot-token>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "<api-key>"),
    (re.compile(r"(api_hash|api_key|token|password|secret)(\"?\s*[=:]\s*\"?)[^\s\"',]+", re.I), r"\1\2<hidden>"),
    (re.compile(r"\+\d[\d\s()-]{8,}\d|\b998\d{9}\b"), "<phone>"),
]


def redact(text: str) -> str:
    for rx, repl in SECRET:
        text = rx.sub(repl, text)
    return text


def log_tail(n: int = 40) -> str:
    p = config.log_path()
    if not p.exists():
        return "(лога нет — демон ни разу не запускался)"
    return "\n".join(p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])


def install_log_tail(n: int = 25) -> str:
    logs = sorted((config.home() / "logs").glob("install-*.log")) if (config.home() / "logs").is_dir() else []
    if not logs:
        return "(лога установки нет)"
    return f"{logs[-1].name}:\n" + "\n".join(logs[-1].read_text(encoding="utf-8", errors="replace").splitlines()[-n:])


def build(lines: int = 40) -> str:
    from . import doctor
    rows = doctor.checks()
    bad = [r for r in rows if not r[0]]
    head = "N1: всё в порядке ✅" if not bad else f"N1: проблем {len(bad)} ❌"
    out = [head, f"{socket.gethostname()} · {platform.system()} {platform.release()} · {time.strftime('%Y-%m-%d %H:%M')}", ""]
    out += [("✅ " if ok else "❌ ") + name + ("" if ok else f" → {hint}") for ok, name, hint in rows]
    out += ["", f"Лог ({config.log_path()}), последние строки:", log_tail(lines)]
    out += ["", "Лог установки, последние строки:", install_log_tail()]
    return redact("\n".join(out))
