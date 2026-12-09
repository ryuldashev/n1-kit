from __future__ import annotations


import hashlib
import io
import json
import zipfile

from n1 import skills


def bundle(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def fake(blob: bytes, sha: str | None = None):
    calls = []

    def manifest():
        calls.append("manifest")
        return {"sha256": sha or hashlib.sha256(blob).hexdigest()}

    def archive():
        calls.append("archive")
        return blob
    return manifest, archive, calls


def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("N1_NO_TELEMETRY", "1")
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


def test_install_then_same(monkeypatch, tmp_path):
    ws = setup(monkeypatch, tmp_path)
    m, a, calls = fake(bundle({"hello/SKILL.md": "hi"}))
    assert skills.sync(ws, m, a) == "synced"
    assert (ws / ".claude/skills/hello/SKILL.md").read_text() == "hi"
    assert skills.sync(ws, m, a) == "same"
    assert calls == ["manifest", "archive", "manifest"]
    assert skills.state()["sha256"] == m()["sha256"]


def test_update_removes_dropped_managed_but_keeps_own(monkeypatch, tmp_path):
    ws = setup(monkeypatch, tmp_path)
    own = ws / ".claude/skills/mine"
    own.mkdir(parents=True)
    (own / "SKILL.md").write_text("own")
    m, a, _ = fake(bundle({"old/SKILL.md": "1", "mine/SKILL.md": "shadow"}))
    skills.sync(ws, m, a)
    assert (own / "SKILL.md").read_text() == "own"
    m, a, _ = fake(bundle({"new/SKILL.md": "2"}))
    assert skills.sync(ws, m, a) == "synced"
    names = sorted(p.name for p in (ws / ".claude/skills").iterdir() if p.is_dir())
    assert names == ["mine", "new"]


def test_sha_mismatch_rejected(monkeypatch, tmp_path):
    ws = setup(monkeypatch, tmp_path)
    m, a, _ = fake(bundle({"hello/SKILL.md": "hi"}), sha="0" * 64)
    assert skills.sync(ws, m, a) == "bad-sha"
    assert not (ws / ".claude/skills/hello").exists()


def test_path_traversal_rejected(monkeypatch, tmp_path):
    ws = setup(monkeypatch, tmp_path)
    m, a, _ = fake(bundle({"../evil/SKILL.md": "x", "ok/SKILL.md": "y"}))
    assert skills.sync(ws, m, a) == "bad-archive"
    assert not (tmp_path / "evil").exists() and not (ws / ".claude/skills/ok").exists()


def test_not_allowed_and_network_errors_never_raise(monkeypatch, tmp_path):
    ws = setup(monkeypatch, tmp_path)
    assert skills.sync(ws, lambda: None, lambda: b"") == "not-allowed"

    def boom():
        raise OSError("down")
    assert skills.sync(ws, boom, boom).startswith("error")


def test_daemon_log_never_contains_task_text():
    import re
    from pathlib import Path
    src = (Path(__file__).parent.parent / "n1" / "daemon.py").read_text(encoding="utf-8")
    calls = [c.replace("len(task)", "") for c in re.findall(r"log\.\w+\(([^\n]*)\)", src)]
    assert calls and not any(re.search(r"\b(task|prompt|answer)\b", c.split('"')[-1]) for c in calls)


def test_root_file_in_bundle_is_ignored_not_fatal(monkeypatch, tmp_path):
    ws = setup(monkeypatch, tmp_path)
    m, a, _ = fake(bundle({"PROMPTS.md": "phrases", "hello/SKILL.md": "hi"}))
    assert skills.sync(ws, m, a) == "synced"
    assert (ws / ".claude/skills/hello/SKILL.md").exists() and not (ws / ".claude/skills/PROMPTS.md").exists()
