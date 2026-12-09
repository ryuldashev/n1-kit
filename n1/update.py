"""Autoupdate: follows the `stable` tag of the public repo (never main). Built side by side, smoke-checked,
then swapped by applyup. Never touches the Telegram session. Opt-out: N1_NO_AUTOUPDATE=1."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from . import config, policy, telemetry

REPO = "ryuldashev/n1-kit"
TAG = "stable"
CHECK_EVERY = 20 * 60
BUSY_RETRY = 60


def disabled() -> bool:
    return os.environ.get("N1_NO_AUTOUPDATE") == "1"


def current_sha() -> str:
    try:
        return json.loads((config.home() / "release.json").read_text(encoding="utf-8")).get("sha", "")
    except (OSError, ValueError):
        return ""


def parse_refs(body: bytes, tag: str = TAG) -> str | None:
    """Pick the tag's commit sha from a git smart-HTTP ref advertisement (peeled ^{} wins)."""
    found = {}
    for line in body.decode("utf-8", "replace").splitlines():
        parts = line.split("\0")[0].split(" ")
        if len(parts) == 2 and len(parts[0]) >= 40:
            found[parts[1]] = parts[0][-40:]
    return found.get(f"refs/tags/{tag}^{{}}") or found.get(f"refs/tags/{tag}")


def fetch_sha() -> str | None:
    # git smart HTTP first: the REST API allows only 60 req/h per IP, and an office NAT shares that.
    try:
        url = f"https://github.com/{REPO}.git/info/refs?service=git-upload-pack"
        with urllib.request.urlopen(url, timeout=10) as r:
            sha = parse_refs(r.read())
        if sha:
            return sha
    except Exception:  # noqa: BLE001 - fall through to the API
        pass
    try:
        with urllib.request.urlopen(f"https://api.github.com/repos/{REPO}/git/ref/tags/{TAG}", timeout=10) as r:
            return json.load(r)["object"]["sha"]
    except Exception:  # noqa: BLE001 - no network / no tag yet: just no update
        return None


def _vpy(venv: Path) -> str:
    return str(venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python"))


def build(sha: str) -> tuple[Path, Path]:
    """Download exactly this version and install it into venv.new. Returns (src_dir, venv_new). Raises on failure."""
    home = config.home()
    rel = home / "releases" / sha[:12]
    shutil.rmtree(rel, ignore_errors=True)
    rel.mkdir(parents=True)
    with urllib.request.urlopen(f"https://github.com/{REPO}/archive/{sha}.zip", timeout=60) as r:
        zipfile.ZipFile(io.BytesIO(r.read())).extractall(rel)
    src = next(p for p in rel.iterdir() if p.is_dir())
    new = home / "venv.new"
    shutil.rmtree(new, ignore_errors=True)
    subprocess.run([sys._base_executable, "-m", "venv", str(new)], check=True, capture_output=True)
    subprocess.run([_vpy(new), "-m", "pip", "install", "-q", str(src)], check=True, capture_output=True, text=True)
    return src, new


def smoke(venv: Path) -> tuple[bool, str]:
    r = subprocess.run([_vpy(venv), "-m", "n1", "doctor", "--smoke"], capture_output=True, text=True,
                       env=dict(os.environ, N1_HOME=str(config.home())), timeout=120)
    return r.returncode == 0, (r.stdout or "") + (r.stderr or "")


def schedule_apply(src: Path, sha: str) -> None:
    flags = (0x00000008 | 0x08000000 | 0x00000200) if sys.platform == "win32" else 0
    subprocess.Popen([sys._base_executable, str(Path(__file__).with_name("applyup.py")), str(config.home()), str(src), sha],
                     creationflags=flags, start_new_session=(sys.platform != "win32"), close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def check_and_update(fetch=fetch_sha, build_fn=build, smoke_fn=smoke, apply_fn=schedule_apply, current=current_sha,
                     busy=lambda: False) -> str:
    """'disabled' | 'no-release' | 'same' | 'off' | 'waiting' | 'declined' | 'busy' | 'failed' | 'scheduled'.
    Never applies while tasks run or wait, nor against the owner's update policy."""
    if disabled():
        return "disabled"
    sha = fetch()
    if not sha:
        return "no-release"
    if sha == current():
        return "same"
    allowed = policy.gate("kit", sha)
    if allowed != "go":
        return allowed
    if busy():
        return "busy"
    telemetry.send("update_check", "update", sha[:8])
    try:
        src, new = build_fn(sha)
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(config.home() / "venv.new", ignore_errors=True)
        telemetry.send("step_fail", "update_build", str(e))
        return "failed"
    ok, tail = smoke_fn(new)
    if not ok:
        shutil.rmtree(new, ignore_errors=True)
        telemetry.send("step_fail", "update_smoke", tail)
        return "failed"
    if busy():  # a task arrived while building
        return "busy"
    apply_fn(src, sha)
    return "scheduled"


def report_last_result() -> None:
    """Called at daemon start: the swap helper cannot send telemetry itself, so we report its result."""
    p = config.home() / "update-result.json"
    try:
        r = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    telemetry.send("update_ok" if r.get("ok") else "step_fail", "update_apply", r.get("tail", ""))
    p.unlink(missing_ok=True)


def mark_installed() -> None:
    """Installer, when it installed the `stable` tag: remember its id so the first check is not a pointless update."""
    sha = fetch_sha()
    if sha:
        (config.home() / "release.json").write_text(json.dumps({"sha": sha}), encoding="utf-8")
