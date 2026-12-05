"""`n1 doctor`: health check that never opens a Telegram connection (talks to the daemon socket only)."""
from __future__ import annotations

import importlib.util
import shutil
import sys
import time
from pathlib import Path

from . import config, ipc, service


def checks(smoke: bool = False) -> list[tuple[bool, str, str]]:
    """(ok, name, hint)"""
    out: list[tuple[bool, str, str]] = []
    cfg = config.load_config()
    out.append((sys.version_info >= (3, 9), f"python {sys.version.split()[0]}", "нужен Python 3.9+"))
    out.append((importlib.util.find_spec("telethon") is not None, "telethon", "pip install telethon"))
    claude = shutil.which(cfg["claude"]) or (sys.platform == "win32" and shutil.which(cfg["claude"], path=str(Path.home() / ".local" / "bin"))) or (Path(cfg["claude"]).exists() and cfg["claude"])
    out.append((bool(claude), f"claude CLI: {claude or 'не найден'}",
                ("установи Claude Code: открой PowerShell и вставь  irm https://claude.ai/install.ps1 | iex" if sys.platform == "win32"
                 else "установи Claude Code: curl -fsSL https://claude.ai/install.sh | bash")))
    out.append((config.config_path().exists(), f"конфиг {config.config_path()}", "запусти n1 init"))
    sec = config.load_secrets()
    out.append((bool(sec.get("api_id") and sec.get("api_hash")), "API_ID / API_HASH", "запусти n1 init"))
    sess = config.home() / "n1.session"
    out.append((sess.exists(), "сессия Telegram (вход выполнен)", "запусти n1 login"))
    ws = Path(cfg["workspace"]).expanduser()
    out.append((ws.is_dir(), f"рабочая папка {ws}", f"mkdir -p {ws}"))
    for v in cfg["vaults"]:
        out.append((Path(v).expanduser().is_dir(), f"vault {v}", "проверь путь в ~/.n1/config.json"))
    if cfg["provider"] == "deepseek":
        from .agent import deepseek_key
        out.append((bool(deepseek_key()), "ключ DeepSeek", "положи ключ в ~/.n1/deepseek.key (chmod 600)"))
    if smoke:  # environment completeness only: no daemon / autostart / kill-switch rows
        return out
    out.append((not config.kill_path().exists(), "kill switch выключен (файла PAUSE нет)", "n1 resume"))
    out.append((service.installed(), "автозапуск установлен", "n1 service install"))
    from . import skills
    st = skills.state()
    if st:
        age = int((time.time() - st.get("synced_at", 0)) / 60)
        out.append((True, f"общие скиллы: {', '.join(st.get('skills', [])) or 'нет'} (sha {st['sha256'][:8]}, {age} мин назад)", ""))
    else:
        out.append((True, "общие скиллы: ещё не подтянуты (подтянутся сами в течение 20 минут)", ""))
    r = ipc.call(config.socket_path(), {"cmd": "ping"}, timeout=5)
    out.append((bool(r.get("ok")), "демон отвечает", r.get("error") or "n1 service install  (или n1 run)"))
    return out


def run(smoke: bool = False) -> int:
    bad = 0
    for ok, name, hint in checks(smoke):
        print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   -> {hint}"))
        bad += not ok
    print("\nВсё в порядке." if not bad else f"\nПроблем: {bad}")
    return 1 if bad else 0
