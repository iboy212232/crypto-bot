import json
from unittest.mock import Mock

import pytest

import live_check as check


@pytest.fixture(autouse=True)
def live_env(monkeypatch):
    monkeypatch.setattr(check, "fails", [])
    monkeypatch.setattr(check, "warns", [])
    monkeypatch.setenv("LIVE_MODE", "live")
    monkeypatch.setenv("LIVE_CONFIRM", "YES")
    monkeypatch.setenv("TRADE_SOL", "0.005")
    monkeypatch.setattr(check.live_gate, "LIVE_ENTRIES_APPROVED", True)


@pytest.mark.parametrize("reason", ["gate", "quote", "confirmation", "preflight", "open"])
def test_no_trade_on_blocker(reason, monkeypatch, tmp_path):
    ex = Mock()
    if reason == "gate":
        monkeypatch.setattr(check.live_gate, "LIVE_ENTRIES_APPROVED", False)
        check.check_config()
        assert "zgoda na nowe zakupy" in check.fails
    elif reason == "quote":
        monkeypatch.setenv("LIVE_MODE", "quote")
    elif reason == "confirmation":
        monkeypatch.delenv("LIVE_CONFIRM")
    elif reason == "open":
        path = tmp_path / "custom.json"
        path.write_text(json.dumps({"done": [], "pos": {}, "live_review": {"x": {}}}))
        monkeypatch.setenv("DEX_STATE_FILE", str(path))
        check.check_state(ex)
        assert check.fails
    else:
        check.fails.append("RPC")
    check.check_trade(ex, 0.005)
    ex.buy_sol.assert_not_called()


@pytest.mark.parametrize("amount", [0, -1, 0.006, float("nan"), float("inf")])
def test_bad_amount(amount):
    ex = Mock()
    check.check_trade(ex, amount)
    ex.buy_sol.assert_not_called()


@pytest.mark.parametrize("actual", [False, True])
def test_sell_only_confirmed_fill(actual):
    ex = Mock()
    ex.sol_balance.return_value = 100000000
    ex.buy_sol.return_value = dict(out_amount=123, sig="buy", execution_actual=actual)
    ex.sell_all.return_value = dict(out_amount=5000000, sig="sell")
    check.check_trade(ex, 0.005)
    if actual:
        ex.sell_all.assert_called_once_with(check.USDC, amount=123)
        assert not check.fails
    else:
        ex.sell_all.assert_not_called()
        assert check.fails


def test_failed_rpc_blocks_cli_trade(monkeypatch, tmp_path):
    ex = Mock()
    ex.slot.side_effect = RuntimeError("private-rpc-url")
    ex.sol_balance.return_value = 100000000
    ex.quote.return_value = dict(out_amount=5000000, router="mock", fee_bps=0)
    monkeypatch.setattr(check, "Jupiter", lambda kp: ex)
    monkeypatch.setattr(check, "check_wallet", lambda: None)
    monkeypatch.setattr(check, "check_config", lambda: "live")
    monkeypatch.setenv("DEX_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setattr(check.sys, "argv", ["live_check.py", "--trade", "--i-understand", "--amount", "0.005"])
    with pytest.raises(SystemExit) as result:
        check.main()
    assert result.value.code == 1
    assert check.fails == ["getSlot"]
    assert ex.quote.call_args_list[0].args[2] == 5000000
    ex.buy_sol.assert_not_called()
