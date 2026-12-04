from pathlib import Path

from n1 import service


def test_units_have_keepalive():
    p = service.render_plist("/v/bin/python", Path("/h/.n1"), "/v/bin:/usr/bin")
    assert "<key>KeepAlive</key><true/>" in p and "/v/bin/python" in p
    import plistlib
    plistlib.loads(p.encode())
    u = service.render_unit("/v/bin/python", Path("/h/.n1"), "/v/bin")
    assert "Restart=always" in u and "ExecStart=/v/bin/python -m n1 run" in u


def test_windows_startup_entry(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert str(service.startup_path()).endswith("Startup/N1.vbs".replace("/", __import__("os").sep))
    v = service.render_vbs(r"C:\Users\Иван\.n1\venv\Scripts\pythonw.exe", Path(r"C:\Users\Иван\.n1"))
    assert 'pythonw.exe"" -m n1 run' in v
    assert v.rstrip().endswith(", 0, False") and "N1_HOME" in v
    p = service.startup_path()
    p.parent.mkdir(parents=True)
    with p.open("w", encoding="utf-16", newline="") as f:
        f.write(v)
    back = p.open(encoding="utf-16", newline="").read()
    assert back == v and "Иван" in back


def test_windows_install_uninstall_symmetric(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "ad"))
    monkeypatch.setenv("N1_HOME", str(tmp_path / "h"))
    monkeypatch.setattr(service.sys, "platform", "win32")
    calls = []
    monkeypatch.setattr(service, "_win_stop", lambda *a, **k: calls.append("stop"))
    monkeypatch.setattr(service, "_win_start", lambda: calls.append("start"))
    assert not service.installed()
    service.install()
    assert service.installed() and calls == ["stop", "start"]
    service.uninstall()
    assert not service.installed()
