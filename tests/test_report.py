from n1 import agent, report


def test_redact_hides_secrets():
    s = report.redact("tok 123456789:AAbbCCddEEffGGhhIIjjKKllMMnnOOppQQ api_hash=abc123 phone +1 555 010 77 42 sk-abcdefghijklmnopqrst")
    assert "AAbb" not in s and "abc123" not in s and "010 77" not in s and "sk-abc" not in s


def test_build_has_doctor_and_log(tmp_path, monkeypatch):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    out = report.build()
    assert out.startswith("N1:") and "демон отвечает" in out and "лога нет" in out


def test_failure_text_maps_login_error():
    assert agent.classify("Error: Invalid API key · Please run /login") == "auth"
    assert "не вошёл" in agent.failure_text("auth", "Invalid API key")


def test_login_refuses_when_daemon_up(monkeypatch):
    import pytest
    from n1 import cli, ipc
    monkeypatch.setattr(ipc, "call", lambda *a, **k: {"ok": True})
    with pytest.raises(SystemExit):
        cli.cmd_login(None)
