import json
from pathlib import Path

from n1 import applyup, update


def test_no_update_when_same(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    (tmp_path / "release.json").write_text(json.dumps({"sha": "abc"}))
    built = []
    r = update.check_and_update(fetch=lambda: "abc", build_fn=lambda s: built.append(s))
    assert r == "same" and not built


def test_opt_out_and_no_release(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    monkeypatch.setenv("N1_NO_AUTOUPDATE", "1")
    assert update.check_and_update(fetch=lambda: "x") == "disabled"
    monkeypatch.delenv("N1_NO_AUTOUPDATE")
    assert update.check_and_update(fetch=lambda: None) == "no-release"


def test_failed_smoke_keeps_old(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    monkeypatch.setenv("N1_NO_TELEMETRY", "1")
    (tmp_path / "venv").mkdir()
    (tmp_path / "venv" / "marker").write_text("old")
    new = tmp_path / "venv.new"
    new.mkdir()
    applied = []
    r = update.check_and_update(fetch=lambda: "def", build_fn=lambda s: (tmp_path / "src", new),
                                smoke_fn=lambda v: (False, "boom"), apply_fn=lambda *a: applied.append(a))
    assert r == "failed" and not applied
    assert (tmp_path / "venv" / "marker").read_text() == "old" and not new.exists()


def test_good_smoke_schedules(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    monkeypatch.setenv("N1_NO_TELEMETRY", "1")
    applied = []
    r = update.check_and_update(fetch=lambda: "def", build_fn=lambda s: (tmp_path / "src", tmp_path / "venv.new"),
                                smoke_fn=lambda v: (True, ""), apply_fn=lambda *a: applied.append(a))
    assert r == "scheduled" and applied


class Proc:
    def __init__(self, rc, out=""):
        self.returncode, self.stdout, self.stderr = rc, out, ""


def _layout(tmp_path):
    home = tmp_path / "h"
    (home / "venv").mkdir(parents=True)
    (home / "venv" / "marker").write_text("old")
    (home / "venv.new").mkdir()
    (home / "venv.new" / "marker").write_text("new")
    (home / "n1.session").write_text("S")
    return home


def test_apply_swaps_on_success(tmp_path):
    home = _layout(tmp_path)
    started = []
    ok = applyup.apply(home, tmp_path / "src", "sha1", run=lambda *a, **k: Proc(0),
                       start=lambda h, v: started.append(v), stop=lambda h: None, wait=1)
    assert ok and (home / "venv" / "marker").read_text() == "new" and started
    assert json.loads((home / "release.json").read_text())["sha"] == "sha1"
    assert (home / "n1.session").read_text() == "S"


def test_apply_rolls_back_on_failed_smoke(tmp_path):
    home = _layout(tmp_path)
    started = []
    calls = {"n": 0}

    def run(cmd, **k):
        calls["n"] += 1
        return Proc(0) if "pip" in cmd else Proc(1, "doctor failed")

    ok = applyup.apply(home, tmp_path / "src", "sha2", run=run, start=lambda h, v: started.append(v),
                       stop=lambda h: None, wait=1)
    assert not ok
    assert (home / "venv" / "marker").read_text() == "old"  # old version is back
    assert not (home / "release.json").exists() and started  # and started again
    assert json.loads((home / "update-result.json").read_text())["ok"] is False
    assert (home / "n1.session").read_text() == "S"


def test_busy_skips_before_build_and_before_apply(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    monkeypatch.setenv("N1_NO_TELEMETRY", "1")
    built = []
    r = update.check_and_update(fetch=lambda: "def", build_fn=lambda s: built.append(s), busy=lambda: True)
    assert r == "busy" and not built

    new = tmp_path / "venv.new"
    new.mkdir()
    state = {"busy": False}

    def build(s):
        state["busy"] = True  # a task arrives while the update is being built
        return tmp_path / "src", new
    applied = []
    r = update.check_and_update(fetch=lambda: "def", build_fn=build, smoke_fn=lambda v: (True, ""),
                                apply_fn=lambda *a: applied.append(a), busy=lambda: state["busy"])
    assert r == "busy" and not applied
