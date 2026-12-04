"""Audit and remove leftovers of previous installs. Never touches ~/.n1 session/config/keys.
Returns human lines; `убрал:` = removed, `нашёл:` = reported only (user folders are never deleted)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from . import config, ipc, service
from .migrate import KEEP


def backup(home: Path | None = None) -> Path | None:
    """Copy session/config/keys to <home>/backup-<ts>/ before anything near them."""
    home = home or config.home()
    have = [k for k in KEEP if (home / k).exists()]
    if not have:
        return None
    bk = home / f"backup-{time.strftime('%Y%m%d-%H%M%S')}"
    bk.mkdir(parents=True, exist_ok=True)
    for k in have:
        shutil.copy2(home / k, bk / k)
    return bk


def _procs() -> list[tuple[int, str]]:
    """(pid, cmdline) of processes that look like an N1 daemon."""
    out: list[tuple[int, str]] = []
    try:
        if sys.platform == "win32":
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '-m n1 run' } | "
                                "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"],
                               capture_output=True, text=True, timeout=30)
        else:
            r = subprocess.run(["pgrep", "-fl", r"-m n1 run|n1 run"], capture_output=True, text=True, timeout=10)
        for line in (r.stdout or "").splitlines():
            parts = line.replace("\t", " ").split(" ", 1)
            if parts[0].isdigit() and int(parts[0]) != os.getpid() and "pgrep" not in line:
                out.append((int(parts[0]), parts[1] if len(parts) > 1 else ""))
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def _kill(pid: int) -> None:
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=15)
        else:
            os.kill(pid, 15)
    except (OSError, subprocess.SubprocessError):
        pass


def _rm(p: Path) -> bool:
    try:
        if p.is_symlink() or p.is_file():
            p.unlink()
        elif p.is_dir():
            shutil.rmtree(p)
        else:
            return False
        return True
    except OSError:
        return False


def audit(kit_dir: Path | None = None, procs: Callable[[], list] = _procs, kill: Callable[[int], None] = _kill,
          platform: str | None = None) -> list[str]:
    plat = platform or sys.platform
    home = config.home()
    removed: list[str] = []
    found: list[str] = []
    alive = bool(ipc.call(config.socket_path(), {"cmd": "ping"}, timeout=3).get("ok"))

    # stale runtime files: only safe when no daemon answers
    if not alive:
        for name in ("n1.sock", "n1.port", "n1.token", "daemon.lock"):
            if (home / name).exists() and _rm(home / name):
                removed.append(f"устаревший файл {name}")
        for pid, cmd in procs():
            kill(pid)
            removed.append(f"зависший процесс агента (pid {pid})")

    # update leftovers: old venvs
    for d in sorted(home.glob("venv.*")) + sorted(home.glob("venv-*")):
        if d.is_dir() and _rm(d):
            removed.append(f"старое окружение {d.name}")

    # broken shims
    shim = Path.home() / ".local" / "bin" / "n1"
    if shim.is_symlink() and not shim.exists() and _rm(shim):
        removed.append("битая ссылка ~/.local/bin/n1")

    # duplicate / old-named autostart entries
    if plat == "darwin":
        for f in (Path.home() / "Library/LaunchAgents").glob("*n1*.plist"):
            if f.name != f"{service.LABEL}.plist":
                subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(f)], capture_output=True)
                if _rm(f):
                    removed.append(f"старый автозапуск {f.name}")
    elif plat == "win32":
        for f in service.startup_path().parent.glob("*"):
            if "n1" in f.name.lower() and f.name != "N1.vbs" and f.suffix.lower() in (".lnk", ".vbs", ".cmd", ".bat"):
                if _rm(f):
                    removed.append(f"старый автозапуск {f.name}")
        try:
            r = subprocess.run(["schtasks", "/query", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=30)
            for line in (r.stdout or "").splitlines():
                name = line.split(",")[0].strip('"').lstrip("\\")
                if name.lower().startswith("n1") or name.lower() == "n1-kit":
                    subprocess.run(["schtasks", "/delete", "/tn", name, "/f"], capture_output=True, timeout=30)
                    removed.append(f"старая задача планировщика {name}")
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        d = Path.home() / ".config/systemd/user"
        for f in d.glob("*n1*.service") if d.exists() else []:
            if f.name != "n1.service":
                subprocess.run(["systemctl", "--user", "disable", "--now", f.name], capture_output=True)
                if _rm(f):
                    removed.append(f"старый автозапуск {f.name}")

    # other clones of the kit: report only
    for base in (Path.home(), Path.home() / "Downloads", Path.home() / "Desktop"):
        for c in base.glob("n1-kit*") if base.exists() else []:
            if c.is_dir() and (kit_dir is None or c.resolve() != Path(kit_dir).resolve()):
                found.append(f"другая копия кода: {c} (я её не трогаю, можно удалить самому)")

    lines = []
    if removed:
        lines.append("убрал: " + "; ".join(removed))
    lines += [f"нашёл: {x}" for x in found]
    if not lines:
        lines.append("убрал: ничего лишнего не нашлось")
    return lines


def run() -> int:
    for line in audit(Path(os.environ["N1_KIT_DIR"]) if os.environ.get("N1_KIT_DIR") else None):
        print(line)
    return 0
