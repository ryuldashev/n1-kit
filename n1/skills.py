"""Shared skills: pulls the team bundle from the hub into <workspace>/.claude/skills/.

Only skill folders this module put there (listed in .n1-managed) are ever replaced or removed; a folder the
owner made by hand wins over a shared one with the same name. Never raises, never blocks the agent.
Opt-out: N1_NO_SKILLS=1.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import __version__, config, policy, telemetry

BASE = os.environ.get("N1_SKILLS_URL", "https://n1.marshub.uz/skills")
MANAGED = ".n1-managed"


def disabled() -> bool:
    return os.environ.get("N1_NO_SKILLS") == "1"


def state() -> dict:
    try:
        return json.loads((config.home() / "skills.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _query() -> str:
    return urllib.parse.urlencode({"id": telemetry.install_id(), "v": telemetry.kit_version(),
                                   "os": platform.system().lower()})


def fetch_manifest() -> dict | None:
    try:
        with urllib.request.urlopen(f"{BASE}/manifest?{_query()}", timeout=10) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def fetch_archive() -> bytes:
    with urllib.request.urlopen(f"{BASE}/archive?{_query()}", timeout=30) as r:
        return r.read(20 * 1024 * 1024)


def _safe_names(z: zipfile.ZipFile) -> bool:
    for n in z.namelist():
        parts = Path(n).parts
        if n.startswith(("/", "\\")) or ".." in parts or ":" in n:
            return False
    return True


def sync(workspace: Path, manifest=fetch_manifest, archive=fetch_archive) -> str:
    try:
        if policy.mode("skills") == "off":
            return "off"
        m = manifest()
        if m is None:
            return "not-allowed"
        sha = m["sha256"]
        root = Path(workspace).expanduser() / ".claude" / "skills"
        managed_file = root / MANAGED
        old = set(managed_file.read_text(encoding="utf-8").split()) if managed_file.exists() else set()
        if sha == state().get("sha256") and all((root / n).is_dir() for n in old):
            return "same"
        allowed = policy.gate("skills", sha)
        if allowed != "go":
            return allowed
        blob = archive()
        if hashlib.sha256(blob).hexdigest() != sha:
            return "bad-sha"
        z = zipfile.ZipFile(io.BytesIO(blob))
        if not _safe_names(z):
            return "bad-archive"
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
            z.extractall(tmp)
            incoming = {p.name for p in Path(tmp).iterdir() if p.is_dir()}
            for name in old:
                shutil.rmtree(root / name, ignore_errors=True)
            placed = set()
            for name in sorted(incoming):
                if (root / name).exists():  # owner's own skill with the same name: keep theirs
                    continue
                shutil.move(str(Path(tmp) / name), str(root / name))
                placed.add(name)
        managed_file.write_text("\n".join(sorted(placed)) + "\n", encoding="utf-8")
        config.home().mkdir(parents=True, exist_ok=True)
        (config.home() / "skills.json").write_text(
            json.dumps({"sha256": sha, "skills": sorted(placed), "synced_at": time.time()}), encoding="utf-8")
        telemetry.send("skills_sync", step=f"sha={sha[:12]} n={len(placed)}", block=True)
        return "synced"
    except Exception as e:  # noqa: BLE001 - shared skills must never take the agent down
        return f"error: {type(e).__name__}"
