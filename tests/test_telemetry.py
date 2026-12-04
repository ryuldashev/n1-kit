import json
import urllib.request

from n1 import telemetry


def test_redaction_strips_personal(monkeypatch, tmp_path):
    monkeypatch.setattr(telemetry.Path, "home", classmethod(lambda c: tmp_path / "user_u"))
    monkeypatch.setattr(telemetry, "_username", lambda: "user_u")
    raw = (r"error C:\Users\Ivanov\AppData\x.py phone +998 90 123 45 67 token 123456789:ABCdefGhIJKlmNoPQRsTUVwxyz0123456789 "
           f"api_hash=abcdef0123 mail me@site.uz {tmp_path}/user_u/.n1/n1.session /Users/ruslan/file sk-ABCDEFGHIJKLMNOPQRST")
    out = telemetry.redact(raw)
    for bad in ("Ivanov", "+998", "ABCdefGhIJ", "abcdef0123", "me@site.uz", "user_u", "/Users/ruslan", "sk-ABCD"):
        assert bad not in out, (bad, out)


def test_payload_has_no_extra_fields(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    d = telemetry.build("step_fail", "pip", "boom", duration_ms=5, secret="x")
    assert set(d) == {"install_id", "os", "os_version", "arch", "python_version", "kit_version", "event", "step",
                      "error_tail", "duration_ms"}
    assert telemetry.install_id() == telemetry.install_id()


def test_failure_never_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    telemetry.send("install_start", block=True)  # must simply return
    monkeypatch.setattr(telemetry, "build", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bug")))
    telemetry.send("install_start", block=True)


def test_opt_out_sends_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    monkeypatch.setenv("N1_NO_TELEMETRY", "1")
    called = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: called.append(1))
    telemetry.send("install_start", block=True)
    assert not called


def test_sends_json(monkeypatch, tmp_path):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    monkeypatch.delenv("N1_NO_TELEMETRY", raising=False)
    got = []

    class R:
        def read(self, n):
            return b""

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: got.append((json.loads(req.data), timeout)) or R())
    telemetry.send("install_done", block=True)
    assert got[0][0]["event"] == "install_done" and got[0][1] == 3
