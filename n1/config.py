"""Config and paths. Everything owner-specific lives in ~/.n1/config.json."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("N1_HOME") or Path.home() / ".n1")


def config_path() -> Path:
    return home() / "config.json"


def secrets_path() -> Path:
    return home() / "secrets.json"


def session_path() -> Path:
    return home() / "n1.session"  # Telethon appends .session itself if missing


def socket_path() -> Path:
    return home() / "n1.sock"


def kill_path() -> Path:
    return home() / "PAUSE"


def log_path() -> Path:
    return home() / "n1.log"


DEFAULTS = {
    "owner_name": "",            # e.g. "Алишер"; asked by `n1 init`
    "owner_id": None,            # auto-detected via get_me()
    "triggers": ["ном", "nom", "n1", "н1"],
    "allow_chats": [],           # chat ids where the agent may answer; Saved Messages is always allowed
    "saved_mode": "all",         # all = any text/voice in Saved Messages is a task; trigger = only with trigger word
    "signature": "",             # default: "— ассистент <agent_name or owner_name>"
    "model": "sonnet",
    "provider": "anthropic",     # anthropic | deepseek (via ANTHROPIC_BASE_URL, like ds-claude)
    "deepseek_model": "deepseek-flash[1m]",
    "deepseek_base_url": "https://api.deepseek.com/anthropic",
    "workspace": str(Path.home() / "n1-workspace"),
    "vaults": [],                # Obsidian vault dirs the agent may read/write
    "claude": "claude",
    "timeout_sec": 900,
    "context_messages": 15,
    "max_parallel": 2,
    "trust": {},                 # {"<telegram user id>": level}: 1 = health and version, 2 = also text tasks, see peer.py
    "agent_name": "",            # full name guests call; default: "Ном" + patronymic from owner_name, e.g. "Ном Тахирович"
    "updates": {"kit": "auto", "skills": "auto"},  # auto | ask | off, see policy.py
    "transcribe_cmd": "",        # optional fallback for voice, e.g. "whisper-cli {file}" -> prints text
}


def default_agent_name(owner_name: str) -> str:
    """"Тахир" -> "Ном Тахирович". Empty when the form is not obvious: the owner names the agent with `n1 name`."""
    first = (owner_name or "").split(" ")[0].strip()
    if re.fullmatch(r"[а-яё-]*[бвгджзклмнпрстфхцчшщ]", first, re.I):
        return f"Ном {first}{'евич' if first[-1].lower() in 'жчшщц' else 'ович'}"
    if re.fullmatch(r"[а-яё-]+[йь]", first, re.I):
        return f"Ном {first[:-1]}евич"
    if re.fullmatch(r"[a-z-]*[b-df-hj-np-tv-xz]", first, re.I):
        return f"Nom {first}ovich"
    return ""


def load_config(path: Path | None = None) -> dict:
    cfg = dict(DEFAULTS)
    p = path or config_path()
    if p.exists():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    if not cfg.get("agent_name"):
        cfg["agent_name"], cfg["agent_name_default"] = default_agent_name(cfg["owner_name"]), True
    if not cfg.get("signature"):
        cfg["signature"] = f"— ассистент {cfg['agent_name'] or cfg['owner_name']}".strip()
    return cfg


def save_config(cfg: dict, path: Path | None = None) -> None:
    p = path or config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def load_secrets() -> dict:
    p = secrets_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def save_secrets(data: dict) -> None:
    p = secrets_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.chmod(p, 0o600)
