"""Swap a freshly built venv in for the active one. STDLIB ONLY and run by the *base* python
(not the venv being replaced, which Windows would lock):  python applyup.py <home> <src> <sha>

Order: stop daemon -> venv.new becomes venv (old kept as venv.old) -> reinstall console scripts there
(their shebangs point at the old path) -> smoke check -> start. Smoke fails: put the old venv back and start it.
The Telegram session files are never touched."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path


def _vpy(venv: Path, w: bool = False) -> str:
    if sys.platform == "win32":
        return str(venv / "Scripts" / ("pythonw.exe" if w else "python.exe"))
    return str(venv / "bin" / "python")


def _stop_daemon(home: Path) -> None:
    try:
        port = int((home / "n1.port").read_text().strip())
        tok = (home / "n1.token").read_text().strip()
        s = socket.create_connection(("127.0.0.1", port), timeout=3)
        s.sendall((json.dumps({"cmd": "stop", "token": tok}) + "\n").encode())
        s.close()
        time.sleep(4)
    except (OSError, ValueError):
        pass


def _rename(a: Path, b: Path, tries: int) -> bool:
    for _ in range(tries):
        try:
            os.replace(a, b)
            return True
        except OSError:
            time.sleep(1)
    return False


def _start(home: Path, venv: Path) -> None:
    env = dict(os.environ, N1_HOME=str(home))
    if sys.platform == "win32":
        subprocess.Popen([_vpy(venv, True), "-m", "n1", "run"], env=env, close_fds=True,
                         creationflags=0x00000008 | 0x08000000 | 0x00000200,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif sys.platform == "darwin":
        subprocess.run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/com.n1.agent"], capture_output=True)
    else:
        subprocess.run(["systemctl", "--user", "restart", "n1.service"], capture_output=True)


def apply(home: Path, src: Path, sha: str, run=subprocess.run, start=_start, stop=_stop_daemon,
          wait: int = 30) -> bool:
    venv, new, old = home / "venv", home / "venv.new", home / "venv.old"
    result = home / "update-result.json"

    def done(ok: bool, tail: str = "") -> bool:
        result.write_text(json.dumps({"ok": ok, "sha": sha, "tail": tail[-500:]}), encoding="utf-8")
        return ok

    if not new.is_dir():
        return done(False, "нет подготовленного окружения")
    stop(home)
    if old.exists():
        shutil.rmtree(old, ignore_errors=True)
    if not _rename(venv, old, wait):
        return done(False, "не удалось освободить старое окружение")
    if not _rename(new, venv, wait):
        _rename(old, venv, 3)
        start(home, venv)
        return done(False, "не удалось включить новое окружение")
    r1 = run([_vpy(venv), "-m", "pip", "install", "-q", "--force-reinstall", "--no-deps", str(src)],
             capture_output=True, text=True)
    r2 = run([_vpy(venv), "-m", "n1", "doctor", "--smoke"], capture_output=True, text=True,
             env=dict(os.environ, N1_HOME=str(home)))
    if r1.returncode != 0 or r2.returncode != 0:
        shutil.rmtree(home / "venv.failed", ignore_errors=True)
        _rename(venv, home / "venv.failed", wait)
        _rename(old, venv, wait)
        shutil.rmtree(home / "venv.failed", ignore_errors=True)
        start(home, venv)
        return done(False, (r1.stderr or "") + (r2.stdout or "") + (r2.stderr or ""))
    (home / "release.json").write_text(json.dumps({"sha": sha}), encoding="utf-8")
    start(home, venv)
    return done(True)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(0 if apply(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]) else 1)
