"""Headless Claude Code runner (optionally on DeepSeek via ANTHROPIC_BASE_URL, like ds-claude)."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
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
           "--output-format", "text"]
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


REASONS = [
    (("not logged in", "/login", "invalid api key", "authentication", "oauth", "401"),
     "Claude не вошёл в аккаунт. Открой Терминал, запусти claude и войди, потом напиши задачу снова."),
    (("permission-mode", "permission mode", "auto mode"),
     "твой Claude не поддерживает авто-режим — включил запасной режим, попробуй ещё раз."),
    (("usage limit", "rate limit", "429", "overloaded", "529"),
     "кончился лимит Claude или сервер перегружен — подожди и повтори."),
    (("enotfound", "econnrefused", "network", "timed out", "getaddrinfo"),
     "нет связи с сервером модели — проверь интернет."),
    (("command not found", "no such file"),
     "не нашёл программу claude — переустанови Claude Code."),
]


def explain(stderr: str) -> str:
    low = (stderr or "").lower()
    for keys, text in REASONS:
        if any(k in low for k in keys):
            return text
    tail = [x for x in (stderr or "").strip().splitlines() if x.strip()]
    return "агент упал: " + (tail[-1][:200] if tail else "без сообщения об ошибке")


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


def run_agent(prompt: str, cfg: dict) -> tuple[bool, str]:
    Path(cfg["workspace"]).expanduser().mkdir(parents=True, exist_ok=True)
    hint = "Подробности: в Терминале n1 report — отправит отчёт тебе в «Избранное», его можно переслать."
    try:
        r = _run(cfg, prompt)
        if r.returncode != 0 and any(k in (r.stderr or "").lower() for k in REASONS[1][0]):
            log.warning("auto permission mode rejected, retrying with acceptEdits")
            r = _run(cfg, prompt, "acceptEdits")
    except subprocess.TimeoutExpired:
        return False, f"Не успел за {cfg['timeout_sec'] // 60} мин — задача слишком длинная для чата."
    except (OSError, RuntimeError) as e:
        log.error("agent not started: %s", e)
        return False, f"Не получилось запустить агента: {explain(str(e))}\n{hint}"
    out = (r.stdout or "").strip()
    if r.returncode != 0 or not out:
        log.error("agent failed rc=%s stderr=%s", r.returncode, (r.stderr or "")[-1500:])
        return False, f"Не получилось выполнить: {explain(r.stderr)}\n{hint}"
    return True, out
