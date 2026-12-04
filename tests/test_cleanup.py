from n1 import cleanup, ipc


def test_cleanup_removes_stale_and_keeps_session(monkeypatch, tmp_path):
    h = tmp_path / ".n1"
    h.mkdir()
    monkeypatch.setenv("N1_HOME", str(h))
    monkeypatch.setattr(cleanup.Path, "home", classmethod(lambda c: tmp_path))
    for n in ("n1.sock", "n1.port", "n1.token", "n1.session", "config.json", "secrets.json"):
        (h / n).write_text("x")
    (h / "venv.old").mkdir()
    (h / "venv").mkdir()
    (tmp_path / ".local/bin").mkdir(parents=True)
    (tmp_path / ".local/bin/n1").symlink_to(tmp_path / "gone")
    (tmp_path / "n1-kit-old").mkdir()
    killed = []
    monkeypatch.setattr(ipc, "call", lambda *a, **k: {"ok": False})
    lines = cleanup.audit(tmp_path / "n1-kit", procs=lambda: [(4242, "x -m n1 run")], kill=killed.append, platform="linux")
    text = "\n".join(lines)
    assert "убрал:" in text and "n1-kit-old" in text and killed == [4242]
    assert not (h / "n1.port").exists() and not (h / "venv.old").exists() and not (tmp_path / ".local/bin/n1").is_symlink()
    for keep in ("n1.session", "config.json", "secrets.json"):
        assert (h / keep).exists()
    assert (h / "venv").exists() and (tmp_path / "n1-kit-old").exists()


def test_cleanup_leaves_live_daemon_alone(monkeypatch, tmp_path):
    h = tmp_path / ".n1"
    h.mkdir()
    monkeypatch.setenv("N1_HOME", str(h))
    monkeypatch.setattr(cleanup.Path, "home", classmethod(lambda c: tmp_path))
    (h / "n1.port").write_text("1")
    monkeypatch.setattr(ipc, "call", lambda *a, **k: {"ok": True})
    killed = []
    cleanup.audit(None, procs=lambda: [(1, "x")], kill=killed.append, platform="linux")
    assert (h / "n1.port").exists() and not killed


def test_backup(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    (tmp_path / "n1.session").write_text("S")
    bk = cleanup.backup()
    assert (bk / "n1.session").read_text() == "S"
