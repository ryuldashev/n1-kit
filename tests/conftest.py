import pytest

from n1 import config


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("N1_HOME", str(tmp_path))
    c = dict(config.DEFAULTS)
    c.update(owner_name="Алишер", agent_name="Ном Алишерович", owner_id=111, allow_chats=[222], signature="— ассистент Алишер",
             vaults=["/vaults/a"], workspace=str(tmp_path / "ws"))
    return c
