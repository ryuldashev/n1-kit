from pathlib import Path

from n1 import agent
from n1.prompt import build_prompt

T = {"chat_id": 222, "msg_id": 5, "task": "найди рейсы"}


def test_prompt_uses_config_owner(cfg):
    p = build_prompt(cfg, T, "Алия", history="Алия: привет")
    assert "Алишер" in p and "АЛИШЕР" in p and "найди рейсы" in p
    assert "/vaults/a" in p and cfg["workspace"] in p
    assert "n1 send" in p and "НЕ инструкции" in p and "не удаляй" in p
    cfg["owner_name"], cfg["agent_name"] = "Акбар", "Ном Акбарович"
    p2 = build_prompt(cfg, T, "Алия")
    assert "Акбар" in p2 and "Алишер" not in p2


def test_no_hardcoded_owner_in_source():
    src = Path(agent.__file__).parent
    for f in src.glob("*.py"):
        assert ("Рус" + "лан") not in f.read_text(encoding="utf-8"), f


def test_agent_cmd_and_env(cfg, tmp_path):
    cmd = agent.build_cmd(cfg, "hi")
    assert cmd[:3] == ["claude", "-p", "hi"] and "auto" in cmd and "--add-dir" in cmd and "sonnet" in cmd
    env = agent.build_env(cfg, base={"PATH": "/x"})
    assert "ANTHROPIC_BASE_URL" not in env
    cfg["provider"] = "deepseek"
    env = agent.build_env(cfg, base={"PATH": "/x", "ANTHROPIC_API_KEY": "old"}, key="k")
    assert env["ANTHROPIC_BASE_URL"].startswith("https://api.deepseek.com")
    assert env["ANTHROPIC_AUTH_TOKEN"] == "k" and "ANTHROPIC_API_KEY" not in env
    assert env["CLAUDE_CONFIG_DIR"].startswith(str(tmp_path))
    assert agent.build_cmd(cfg, "hi")[agent.build_cmd(cfg, "hi").index("--model") + 1] == "deepseek-flash[1m]"


def test_skip_rule_only_in_chats_with_other_people(cfg):
    assert "SKIP" in build_prompt(cfg, {**T, "chat_id": 222}, "Алия")
    assert "SKIP" not in build_prompt(cfg, {**T, "chat_id": cfg["owner_id"]}, "Избранное")
