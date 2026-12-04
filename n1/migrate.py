"""Move an N1 that lives inside WSL to native Windows. The WSL daemon is stopped and disabled FIRST:
the same Telegram session must never run in two places (AUTH_KEY_DUPLICATED -> account risk)."""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

Runner = Callable[[list], "subprocess.CompletedProcess"]
KEEP = ("config.json", "secrets.json", "n1.session", "n1.session-journal", "deepseek.key", "install_id")


def _run(args: list) -> "subprocess.CompletedProcess":
    return subprocess.run(args, capture_output=True, timeout=60)


def _decode(b: bytes) -> str:
    if b[:2] in (b"\xff\xfe", b"\xfe\xff") or (len(b) > 1 and b[1:2] == b"\x00"):
        return b.decode("utf-16", errors="replace").replace("\x00", "")
    return b.decode("utf-8", errors="replace")


def list_distros(run: Runner = _run) -> list[str]:
    try:
        r = run(["wsl.exe", "-l", "-q"])
    except (OSError, subprocess.SubprocessError):
        return []
    if r.returncode != 0:
        return []
    return [x.strip().lstrip("﻿") for x in _decode(r.stdout).splitlines()
            if x.strip() and "docker-desktop" not in x]


def _sh(distro: str, script: str, run: Runner) -> tuple[int, str]:
    r = run(["wsl.exe", "-d", distro, "-e", "sh", "-c", script])
    return r.returncode, _decode(r.stdout or b"").strip()


def find_n1(distro: str, run: Runner = _run) -> bool:
    rc, out = _sh(distro, "test -d ~/.n1 && echo yes", run)
    return out.endswith("yes")


STOP_SCRIPT = ("systemctl --user stop n1 2>/dev/null; systemctl --user disable n1 2>/dev/null; "
               "pkill -f 'n1 run' 2>/dev/null; pkill -f 'python.* -m n1' 2>/dev/null; sleep 2; true")
ALIVE_SCRIPT = "pgrep -f 'n1 run|-m n1 run' >/dev/null 2>&1 && echo alive || echo stopped"


def stop_and_verify(distro: str, run: Runner = _run, sleep: Callable[[float], None] = time.sleep) -> bool:
    _sh(distro, STOP_SCRIPT, run)
    for _ in range(3):
        _, out = _sh(distro, ALIVE_SCRIPT, run)
        if out.endswith("stopped"):
            return True
        _sh(distro, "pkill -9 -f 'n1 run'; true", run)
        sleep(1)
    return False


def wsl_home_path(distro: str, run: Runner = _run) -> Path | None:
    rc, out = _sh(distro, "wslpath -w ~/.n1", run)
    return Path(out) if rc == 0 and out else None


def migrate(dest: Path, run: Runner = _run, say: Callable[[str], None] = print,
            sleep: Callable[[float], None] = time.sleep, wsl_src: Callable[[str], Path | None] | None = None) -> str:
    """Returns 'none' (no WSL N1), 'skipped' (already native), 'migrated', or 'refused'."""
    distros = [d for d in list_distros(run) if find_n1(d, run)]
    if not distros:
        return "none"
    if (dest / "n1.session").exists():
        say("Нашёл старую копию N1 в WSL, но на Windows вход уже есть — ничего не копирую.")
        for d in distros:  # still make sure the old one cannot fight for the session
            if not stop_and_verify(d, run, sleep):
                say(f"Старый агент в WSL ({d}) не выключается. Открой Ubuntu и выполни: systemctl --user disable --now n1")
                return "refused"
        return "skipped"
    for d in distros:
        say(f"Нашёл N1 в WSL ({d}). Сначала выключаю его там — две копии с одним входом Telegram нельзя.")
        if not stop_and_verify(d, run, sleep):
            say("Не удалось убедиться, что старый агент в WSL остановлен. Перенос отменён, чтобы не потерять вход в Telegram. "
                "Нажми «N1 — отчёт» и перешли отчёт.")
            return "refused"
        src = wsl_src(d) if wsl_src else wsl_home_path(d, run)
        if not src or not src.is_dir():
            say("Не смог открыть папку .n1 внутри WSL. Перенос отменён.")
            return "refused"
        dest.mkdir(parents=True, exist_ok=True)
        if any((dest / k).exists() for k in KEEP):
            bk = dest / f"backup-{time.strftime('%Y%m%d-%H%M%S')}"
            bk.mkdir()
            for k in KEEP:
                if (dest / k).exists():
                    shutil.copy2(dest / k, bk / k)
        for k in KEEP:
            if (src / k).exists():
                shutil.copy2(src / k, dest / k)
        say("Вход Telegram, настройки и ключи перенесены на Windows. Старая копия в WSL выключена и не тронута.")
        return "migrated"
    return "none"


if __name__ == "__main__":  # pragma: no cover
    from . import config
    sys.exit(0 if migrate(config.home()) != "refused" else 3)
