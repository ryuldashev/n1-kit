"""Autostart: launchd (macOS), systemd --user (Linux), Startup-folder .vbs (Windows, no admin, no console window).
mac/Linux have KeepAlive/Restart; Windows relaunches at logon and via `n1 restart`."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

from . import config

LABEL = "com.n1.agent"


def plist_path() -> Path:
    return Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def unit_path() -> Path:
    return Path.home() / ".config/systemd/user/n1.service"


def startup_path() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "N1.vbs"


def render_vbs(pythonw: str, home: Path) -> str:
    """Hidden launch (window style 0) of `pythonw -m n1 run`. Written as UTF-16 so non-ASCII profile paths survive."""
    q = lambda x: x.replace('"', '""')  # noqa: E731
    cmd = f'"{q(pythonw)}" -m n1 run'
    return (f'Set sh = CreateObject("WScript.Shell")\r\n'
            f'sh.Environment("Process")("N1_HOME") = "{q(str(home))}"\r\n'
            f'sh.Run "{q(cmd)}", 0, False\r\n')


def pythonw() -> str:
    w = Path(sys.executable).with_name("pythonw.exe")
    return str(w if w.exists() else sys.executable)


def render_plist(python: str, home: Path, path_env: str) -> str:
    log = home / "n1.log"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key><array>
    <string>{escape(python)}</string><string>-m</string><string>n1</string><string>run</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>{escape(path_env)}</string>
    <key>N1_HOME</key><string>{escape(str(home))}</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>{escape(str(log))}</string>
  <key>StandardErrorPath</key><string>{escape(str(log))}</string>
</dict></plist>
"""


def render_unit(python: str, home: Path, path_env: str) -> str:
    return f"""[Unit]
Description=N1 personal Telegram agent
After=network-online.target

[Service]
ExecStart={python} -m n1 run
Environment=PATH={path_env}
Environment=N1_HOME={home}
Restart=always
RestartSec=10
StandardOutput=append:{home / 'n1.log'}
StandardError=append:{home / 'n1.log'}

[Install]
WantedBy=default.target
"""


def _path_env() -> str:
    extra = [str(Path(sys.executable).parent), str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    return os.pathsep.join(extra + [os.environ.get("PATH", "/usr/bin:/bin")])


def _win_start() -> None:
    flags = 0x00000008 | 0x08000000 | 0x00000200  # DETACHED_PROCESS | CREATE_NO_WINDOW | NEW_PROCESS_GROUP
    subprocess.Popen([pythonw(), "-m", "n1", "run"], creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env=dict(os.environ, N1_HOME=str(config.home())))


def _win_stop(wait: float = 15) -> None:
    import time
    from . import ipc
    ipc.call(config.socket_path(), {"cmd": "stop"}, timeout=5)
    end = time.time() + wait
    while time.time() < end and ipc.call(config.socket_path(), {"cmd": "ping"}, timeout=2).get("ok"):
        time.sleep(0.5)


def restart() -> str:
    if sys.platform == "win32":
        _win_stop()
        _win_start()
        return "Агент перезапущен."
    if sys.platform == "darwin":
        subprocess.run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    else:
        subprocess.run(["systemctl", "--user", "restart", "n1.service"], capture_output=True)
    return "Агент перезапущен."


def install() -> str:
    config.home().mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        p = startup_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w", encoding="utf-16", newline="") as f:
            f.write(render_vbs(pythonw(), config.home()))
        _win_stop()
        _win_start()
        return f"автозапуск при входе в Windows: {p}"
    if sys.platform == "darwin":
        p = plist_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render_plist(sys.executable, config.home(), _path_env()), encoding="utf-8")
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(p)], capture_output=True)
        r = subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(p)], capture_output=True, text=True)
        return f"launchd: {p}" + ("" if r.returncode == 0 else f" (ошибка: {r.stderr.strip()})")
    p = unit_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_unit(sys.executable, config.home(), _path_env()), encoding="utf-8")
    for cmd in (["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable", "--now", "n1.service"],
                ["systemctl", "--user", "restart", "n1.service"]):
        subprocess.run(cmd, capture_output=True)
    subprocess.run(["loginctl", "enable-linger", os.environ.get("USER", "")], capture_output=True)
    return f"systemd --user: {p}"


def uninstall() -> str:
    if sys.platform == "win32":
        _win_stop()
        startup_path().unlink(missing_ok=True)
        return "автозапуск снят"
    if sys.platform == "darwin":
        p = plist_path()
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(p)], capture_output=True)
        p.unlink(missing_ok=True)
        return "launchd-агент снят"
    subprocess.run(["systemctl", "--user", "disable", "--now", "n1.service"], capture_output=True)
    unit_path().unlink(missing_ok=True)
    return "systemd-юнит снят"


def installed() -> bool:
    if sys.platform == "win32":
        return startup_path().exists()
    return (plist_path() if sys.platform == "darwin" else unit_path()).exists()
