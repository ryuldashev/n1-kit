"""Headless Claude Code runner (optionally on DeepSeek via ANTHROPIC_BASE_URL, like ds-claude)."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import config

log = logging.getLogger("n1")


def deepseek_key() -> str | None:
    if os.environ.get("DEEPSEEK_API_KEY"):
        return os.environ["DEEPSEEK_API_KEY"].strip()
    f = config.home() / "deepseek.key"
    if f.exists():
        return "".join(f.read_text(encoding="utf-8").split())
    if sys.platform == "darwin":
        r = subprocess.run(["security", "find-generic-password", "-s", "n1-deepseek", "-a",
                            os.environ.get("USER", ""), "-w"], capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout.strip()
    return None


def build_cmd(cfg: dict, prompt: str) -> list[str]:
    model = cfg["deepseek_model"] if cfg["provider"] == "deepseek" else cfg["model"]
    cmd = [cfg["claude"], "-p", prompt, "--model", model, "--permission-mode", "auto",
           "--output-format", "json"]
    for v in cfg["vaults"]:
        cmd += ["--add-dir", str(Path(v).expanduser())]
    return cmd


def build_env(cfg: dict, base: dict | None = None, key: str | None = None) -> dict:
    env = dict(os.environ if base is None else base)
    bin_dir = str(Path(sys.executable).parent)
    env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")  # so the agent can call `n1 send`
    env["N1_HOME"] = str(config.home())
    if cfg["provider"] == "deepseek":
        key = key or deepseek_key()
        if not key:
            raise RuntimeError("DeepSeek key not found (DEEPSEEK_API_KEY, ~/.n1/deepseek.key or Keychain n1-deepseek)")
        profile = config.home() / "claude-ds"  # isolated profile: personal ~/.claude must not reach DeepSeek
        profile.mkdir(parents=True, exist_ok=True)
        for k in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"):
            env.pop(k, None)
        m = cfg["deepseek_model"]
        env.update({
            "CLAUDE_CONFIG_DIR": str(profile),
            "ANTHROPIC_BASE_URL": cfg["deepseek_base_url"],
            "ANTHROPIC_AUTH_TOKEN": key,
            "ANTHROPIC_MODEL": m,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": m,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": m,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": m,
            "CLAUDE_CODE_SUBAGENT_MODEL": m,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
        })
    return env


HINT = "Подробности: в Терминале n1 report — отправит отчёт тебе в «Избранное», его можно переслать."

ADVICE = {
    "auth": "Claude не вошёл в аккаунт или ключ не подходит. Открой Терминал, запусти claude и войди, потом напиши задачу снова.",
    "limit": "Кончился лимит Claude. Подожди до сброса лимита или пополни кредиты, потом напиши снова.",
    "overloaded": "Сервер Claude перегружен. Подожди минуту и повтори.",
    "network": "Нет связи с сервером модели. Проверь интернет, VPN и прокси, потом повтори.",
    "region_blocked": "Сеть, из которой идёт запрос, не пускают к Claude (регион, VPN или прокси). Смени сеть или VPN.",
    "safeguards": "Защита Claude остановила запрос. Переформулируй задачу.",
    "permission_mode": "Эта версия Claude не поддерживает нужный режим разрешений. Обнови Claude Code.",
    "timeout": "Не успел вовремя: задача слишком долгая для чата.",
    "not_found": "Не нашёл программу claude. Переустанови Claude Code.",
    "interrupted": "Связь оборвалась посреди ответа. Повтори задачу.",
    "empty": "Агент вернул пустой ответ. Попробуй переформулировать задачу.",
    "internal": "Внутренняя ошибка агента, задача не выполнена. Повтори позже.",
    "unknown": "Агент упал по неизвестной причине.",
}
NO_REASON = {"timeout", "not_found", "empty", "internal"}  # no Claude message to quote


@dataclass
class AgentResult:
    ok: bool
    text: str
    code: str = ""
    status: str = "-"


def _status(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def classify(text: str, status=None) -> str:
    """Short stable failure code. Call ONLY for failed runs: a successful answer may mention 401 or network."""
    low = (text or "").lower()
    st = _status(status)
    if "safeguards" in low or "legal/aup" in low:
        return "safeguards"
    if "permission-mode" in low or "permission mode" in low or "auto mode" in low:
        return "permission_mode"
    if st == 429:
        return "limit"
    if st == 529:
        return "overloaded"
    if st in (502, 503, 504) and "api error" in low:
        return "overloaded"
    if st == 401:
        return "auth"
    if st == 403:
        return "region_blocked" if any(k in low for k in ("blocked before", "isn't allowed", "region")) else "auth"
    if any(k in low for k in ("usage limit", "rate limit", "hour limit", "usage credits", "429")):
        return "limit"
    if "overloaded" in low or "529" in low:
        return "overloaded"
    if any(k in low for k in ("blocked before", "unsupported region", "isn't allowed")):
        return "region_blocked"
    if any(k in low for k in ("mid-response", "went to sleep", "connection lost")):
        return "interrupted"
    if any(k in low for k in ("not logged in", "/login", "login expired", "invalid api key", "authenticate",
                              "authentication", "oauth", "organization has disabled", "key not found", "401")):
        return "auth"
    if any(k in low for k in ("enotfound", "econnrefused", "econnreset", "etimedout", "can't reach", "no response from api",
                              "connection dropped", "connection refused", "getaddrinfo", "network", "timed out", "dns")):
        return "network"
    if any(k in low for k in ("command not found", "no such file", "not recognized as")):
        return "not_found"
    return "unknown"


def failure_text(code: str, reason: str = "") -> str:
    out = ADVICE.get(code, ADVICE["unknown"])
    lines = [x.strip() for x in (reason or "").splitlines() if x.strip()]
    if lines and code not in NO_REASON:
        out += f"\nОтвет Claude: {lines[0][:300]}"
    return out + "\n" + HINT


def _result_dict(stdout: str) -> dict | None:
    """The result object of `--output-format json`, tolerant to extra lines, arrays and missing fields."""
    dec = json.JSONDecoder()
    cands = [(0, stdout.strip())] if stdout.strip() else []
    for m in list(re.finditer(r"(?m)^[ \t]*[\[{]", stdout))[-50:][::-1]:
        cands.append((m.end() - 1, stdout))
    for pos, src in cands:
        try:
            obj, _ = dec.raw_decode(src, pos)
        except ValueError:
            continue
        for o in (reversed(obj) if isinstance(obj, list) else [obj]):
            if isinstance(o, dict) and (o.get("type") == "result" or "result" in o or "is_error" in o):
                return o
    return None


def interpret(rc: int, stdout: str, stderr: str) -> AgentResult:
    stdout, stderr = stdout or "", stderr or ""
    d = _result_dict(stdout)
    if d is None:
        out = stdout.strip()
        if rc == 0 and out:
            return AgentResult(True, out)
        reason = out or stderr.strip()
        if rc == 0:
            return AgentResult(False, failure_text("empty"), "empty")
        code = classify(out + "\n" + stderr)
        return AgentResult(False, failure_text(code, reason), code)
    res = d.get("result")
    res = res if isinstance(res, str) else ""
    if rc == 0 and d.get("is_error") is not True:
        if res.strip():
            return AgentResult(True, res.strip())
        return AgentResult(False, failure_text("empty"), "empty")
    status = _status(d.get("api_error_status"))
    reason = res.strip() or stderr.strip()
    code = classify(res + "\n" + stderr, status)
    if code == "unknown" and not reason:
        code = "empty"
    return AgentResult(False, failure_text(code, reason), code, str(status) if status is not None else "-")


def _run(cfg: dict, prompt: str, mode: str | None = None):
    cmd = build_cmd(cfg, prompt)
    if mode:
        cmd[cmd.index("--permission-mode") + 1] = mode
    env = build_env(cfg)
    if sys.platform == "win32":  # resolve claude.exe / claude.cmd and keep the daemon console-less
        found = shutil.which(cmd[0], path=env.get("PATH")) or shutil.which(cmd[0], path=str(Path.home() / ".local" / "bin"))
        cmd[0] = found or cmd[0]
    extra = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # CREATE_NO_WINDOW
    return subprocess.run(cmd, cwd=str(Path(cfg["workspace"]).expanduser()),
                          env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=cfg["timeout_sec"], stdin=subprocess.DEVNULL, **extra)


def run_agent(prompt: str, cfg: dict) -> AgentResult:
    Path(cfg["workspace"]).expanduser().mkdir(parents=True, exist_ok=True)
    try:
        r = _run(cfg, prompt)
        res = interpret(r.returncode, r.stdout, r.stderr)
        if not res.ok and res.code == "permission_mode":
            log.warning("auto permission mode rejected, retrying with acceptEdits")
            r = _run(cfg, prompt, "acceptEdits")
            res = interpret(r.returncode, r.stdout, r.stderr)
    except subprocess.TimeoutExpired:
        return AgentResult(False, f"Не успел за {max(1, cfg['timeout_sec'] // 60)} мин — задача слишком длинная для чата.\n{HINT}", "timeout")
    except (OSError, RuntimeError) as e:
        log.error("agent not started: %s", e)
        code = "not_found" if isinstance(e, FileNotFoundError) else classify(str(e))
        return AgentResult(False, failure_text(code, str(e) if code != "not_found" else ""), code)
    if not res.ok:
        log.error("agent failed code=%s status=%s rc=%s stdout=%s stderr=%s", res.code, res.status, r.returncode,
                  (r.stdout or "")[-800:], (r.stderr or "")[-800:])
    return res
