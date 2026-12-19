import json
import os
from unittest.mock import Mock, patch

import pytest

import android_api
import android_entry
import shadow_wallet as sw


@pytest.fixture
def phone(tmp_path):
    with patch.dict(os.environ, {}, clear=True):
        (tmp_path / ".env").write_text("LIVE_MODE=live\nLIVE_CONFIRM=YES\nCOPY_LIVE_ENABLED=YES\n")
        yield str(tmp_path)


def test_phone_default_and_revision(phone):
    data = json.loads(android_api.shadow_state(phone))
    assert data["ok"] and not data["active"] and data["config"]["mode"] == "paper"
    assert len(data["wallets"]) == 4 and all(w["cash"] == sw.START for w in data["wallets"])
    assert os.environ["LIVE_MODE"] == "quote" and not os.environ["LIVE_CONFIRM"]
    assert os.environ["COPY_LIVE_ENABLED"] == "NO"
    def update(**changes):
        return json.loads(android_api.shadow_update(phone, json.dumps(changes)))
    assert not update(mode="live", revision=0)["ok"]
    assert not update(mode="shadow", revision=0, amount=0.005)["ok"]
    assert update(mode="shadow", revision=0)["ok"]
    assert not update(mode="paper", revision=0)["ok"]
    assert update(mode="paused")["ok"]
    assert json.loads(android_api.shadow_state(phone))["config"]["mode"] == "paused"


def test_mobile_alerts_use_callback(phone):
    import dex_bot
    callback = Mock()
    with patch.object(dex_bot, "PHONE", True), patch.object(dex_bot, "mobile_notify", callback):
        dex_bot._notify("shadow_problem", "id", "title", "body")
    callback.assert_called_once_with("shadow_problem", "id", "title", "body")
