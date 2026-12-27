import pytest

from tools import setup


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("LIVE_MODE=quote\n", encoding="utf-8")
    monkeypatch.setattr(setup, "ENV", str(path))
    return path


@pytest.mark.parametrize("value", ["https://rpc\nLIVE_CONFIRM=YES", "x\r", "x\u2028LIVE_CONFIRM=YES"])
def test_newline_in_value_is_rejected_before_anything_is_written(env, value):
    with pytest.raises(SystemExit):
        setup.write_env({"SOLANA_RPC": value})
    assert env.read_text(encoding="utf-8") == "LIVE_MODE=quote\n"
    assert len(list(env.parent.iterdir())) == 1


def test_only_newest_backups_are_kept(env):
    for i in range(7):
        (env.parent / f".env.bak.2020010{i + 1}-000000").write_text("old")
    (env.parent / ".env.bak.mine").write_text("manual")
    setup.write_env({"SOLANA_RPC": "https://rpc", "EMPTY": ""})
    names = sorted(p.name for p in env.parent.glob(".env.bak.*"))
    assert len(names) == setup.ENV_BACKUPS_KEEP + 1 and ".env.bak.mine" in names
    assert ".env.bak.20200107-000000" in names and ".env.bak.20200101-000000" not in names
