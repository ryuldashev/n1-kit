import json
import subprocess

import pytest

from n1 import agent


def cp(stdout="", stderr="", rc=0):
    return subprocess.CompletedProcess(["claude"], rc, stdout, stderr)


def err(text, status=None, rc=1):
    d = {"type": "result", "subtype": "success", "is_error": True, "result": text, "num_turns": 1}
    if status is not None:
        d["api_error_status"] = status
    return cp(json.dumps(d), "", rc)


def run(monkeypatch, cfg, *results):
    calls = []
    it = iter(results)

    def fake(cfg_, prompt, mode=None):
        calls.append(mode)
        r = next(it)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(agent, "_run", fake)
    return agent.run_agent("hi", cfg), calls


FAILURES = [
    ("You've hit your 5-hour limit · resets 5am (Asia/Tashkent) · out of usage credits", 429, "limit"),
    ("You're out of usage credits. Run /usage-credits to keep using Fable 5.1 or /model to switch models.", 429, "limit"),
    ("API Error: 529 Overloaded. This is a server-side issue, usually temporary — try again in a moment.", 529, "overloaded"),
    ("API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND)", None, "network"),
    ("API Error: Connection refused — a firewall or proxy may be blocking it (ECONNREFUSED)", None, "network"),
    ("API Error: Connection dropped (ECONNRESET)", None, "network"),
    ("API Error: No response from API (waited 3m).", None, "network"),
    ("API Error: Connection lost mid-response. The response above may be incomplete.", None, "interrupted"),
    ("API Error: Your computer went to sleep mid-response. The response above may be incomplete.", None, "interrupted"),
    ("API Error: Request blocked before it reached Anthropic's API (HTTP 403) · the network this request came from "
     "isn't allowed: usually an unsupported region, or a VPN, proxy", 403, "region_blocked"),
    ("Your organization has disabled Claude subscription access for Claude Code · Use an Anthropic API key instead, "
     "or ask your admin to enable access", 403, "auth"),
    ("Login expired · Please run /login", None, "auth"),
    ("Failed to authenticate: OAuth session expired and could not be refreshed", None, "auth"),
    ("Invalid API key · Fix external API key", 401, "auth"),
    ("API Error: Opus 5.5's safeguards flagged this message (https://www.anthropic.com/legal/aup).", None, "safeguards"),
    ("something nobody has seen", None, "unknown"),
]


@pytest.mark.parametrize("text,status,code", FAILURES)
def test_classify_real_messages(text, status, code):
    assert agent.classify(text, status) == code
    assert agent.classify(text, None) == code or status is not None  # text alone is enough where it is specific


@pytest.mark.parametrize("text,status,code", FAILURES)
def test_run_agent_failure_from_json(monkeypatch, cfg, text, status, code):
    r, _ = run(monkeypatch, cfg, err(text, status))
    assert r.ok is False and r.code == code
    assert text.splitlines()[0][:300] in r.text and "n1 report" in r.text
    assert r.status == (str(status) if status else "-")


def test_status_beats_text():
    assert agent.classify("API Error: Connection dropped", 429) == "limit"
    assert agent.classify("whatever", 401) == "auth"


def test_real_bad_key_sample(monkeypatch, cfg):
    sample = ('{"type":"result","subtype":"success","is_error":true,"api_error_status":401,'
              '"api_error_type":"authentication_error","terminal_reason":"api_error",'
              '"result":"Invalid API key · Fix external API key","session_id":"s","num_turns":1}')
    r, _ = run(monkeypatch, cfg, cp(sample, "", 1))
    assert (r.ok, r.code, r.status) == (False, "auth", "401")
    assert "Invalid API key" in r.text


def test_is_error_with_rc_zero_is_failure(monkeypatch, cfg):
    r, _ = run(monkeypatch, cfg, err("Login expired · Please run /login", rc=0))
    assert not r.ok and r.code == "auth"


def test_success_text_is_never_classified(monkeypatch, cfg):
    ok = cp(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": False,
                        "result": "HTTP 401 means unauthorized; a network error is a rate limit problem"}))
    r, _ = run(monkeypatch, cfg, ok)
    assert r.ok and "401" in r.text and r.code == ""


def test_json_tolerance(monkeypatch, cfg):
    good = json.dumps({"type": "result", "is_error": False, "result": "да"})
    for out in (good, "warning: x\n" + good + "\n", "{\n \"type\": \"result\",\n \"result\": \"да\"\n}",
                json.dumps([{"type": "system"}, {"type": "result", "result": "да"}]),
                json.dumps({"result": "да"})):
        r, _ = run(monkeypatch, cfg, cp(out))
        assert r.ok and r.text == "да", out


def test_plain_text_rc0_is_answer(monkeypatch, cfg):
    r, _ = run(monkeypatch, cfg, cp("просто ответ\n"))
    assert r.ok and r.text == "просто ответ"


def test_empty_is_failure(monkeypatch, cfg):
    for r0 in (cp(""), cp(json.dumps({"type": "result", "is_error": False, "result": ""}))):
        r, _ = run(monkeypatch, cfg, r0)
        assert not r.ok and r.code == "empty"


def test_nonzero_plain_text(monkeypatch, cfg):
    r, _ = run(monkeypatch, cfg, cp("Login expired · Please run /login", "", 1))
    assert not r.ok and r.code == "auth" and "Login expired" in r.text
    r, _ = run(monkeypatch, cfg, cp("", "boom: weird", 1))
    assert not r.ok and r.code == "unknown" and "boom: weird" in r.text


def test_timeout_and_not_found(monkeypatch, cfg):
    cfg["timeout_sec"] = 600
    r, _ = run(monkeypatch, cfg, subprocess.TimeoutExpired("claude", 600))
    assert (r.ok, r.code) == (False, "timeout") and "10 мин" in r.text
    r, _ = run(monkeypatch, cfg, FileNotFoundError("claude"))
    assert (r.ok, r.code) == (False, "not_found")
    r, _ = run(monkeypatch, cfg, RuntimeError("DeepSeek key not found"))
    assert (r.ok, r.code) == (False, "auth")


def test_permission_mode_retry_reads_stdout(monkeypatch, cfg):
    bad = err("Error: --permission-mode auto is not available", rc=1)
    good = cp(json.dumps({"type": "result", "is_error": False, "result": "ok"}))
    r, calls = run(monkeypatch, cfg, bad, good)
    assert r.ok and calls == [None, "acceptEdits"]
    r, calls = run(monkeypatch, cfg, bad, bad)
    assert not r.ok and r.code == "permission_mode" and calls == [None, "acceptEdits"]


def test_reason_is_first_line_capped(monkeypatch, cfg):
    r, _ = run(monkeypatch, cfg, err("Login expired " + "x" * 500 + "\nsecond line", 401))
    assert "second line" not in r.text and "x" * 300 not in r.text


def test_command_asks_for_json(cfg):
    cmd = agent.build_cmd(cfg, "hi")
    assert cmd[cmd.index("--output-format") + 1] == "json"


def test_http_status_wins_over_permission_mode_words():
    assert agent.classify("auto mode is unavailable", 429) == "limit"
    assert agent.classify("auto mode is unavailable") == "permission_mode"
