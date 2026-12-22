import json
import time
from unittest.mock import MagicMock, patch

import pytest
from solders.keypair import Keypair

import dex_bot
import helius_webhook
import wallet_discovery as wd
from gui import app
from ml.ml_base.copy_trading import CopyWatchlist
from settings_admin import validate


def key():
    return str(Keypair().pubkey())


def test_import_500(tmp_path):
    keys = [key() for _ in range(500)]
    watch = CopyWatchlist(tmp_path / "watch.db")
    body = {"action": "discover", "addresses": "address\n" + "\n".join(keys + [keys[0]])}
    with patch.object(app, "CopyWatchlist", return_value=watch), patch.object(wd.requests, "post") as post:
        post.return_value.json.return_value = {"result": {"value": [{"owner": wd.SYSTEM, "space": 0}]*100}}
        assert app._manage_watchlist(body)[2]["imported"] == 500
        assert post.call_count == 5
        assert watch.addresses() == []  # new imports never activate legacy copy
        assert set(watch.discovery_addresses()) == set(keys)
        assert app._manage_watchlist(dict(action="toggle", address=keys[0]))[0]
        assert app._manage_watchlist(body)[2]["imported"] == 0
        assert len(watch.discovery_addresses()) == 499
        post.return_value.json.return_value = {"error": {}}
        assert not app._manage_watchlist(dict(action="discover", addresses=key()))[0]
        assert len(watch.get_entries()) == 500


def test_types_and_validation():
    k = key()
    assert wd.parse_addresses(json.dumps([{"address": k}, k])) == [k]
    assert wd.parse_addresses(k + "," + k) == [k]
    for raw in ("", "A"*32, k + "\ninvalid", "[1,2,3]", " ".join([k]*1001)):
        with pytest.raises(ValueError):
            wd.parse_addresses(raw)
    assert wd.account_type(k, None) == "unknown"
    assert wd.account_type(k, {"executable": True}) == "program"
    assert wd.account_type(k, {"owner": next(iter(wd.TOKEN_PROGRAMS))}) == "token"


def buy(owner, mint):
    row = dict(owner=owner, mint=mint, uiTokenAmount=dict(amount="200", decimals=2, uiAmountString="2"))
    return dict(blockTime=int(time.time()), transaction=dict(signatures=["sig"],
                message=dict(accountKeys=[owner, next(iter(wd.DEX))], header=dict(numRequiredSignatures=1),
                             instructions=[dict(programIdIndex=1)])),
                meta=dict(err=None, preTokenBalances=[], postTokenBalances=[row], fee=5000,
                          preBalances=[100000000], postBalances=[84995000]))


def test_discovery_only_no_copy_or_market(monkeypatch):
    monkeypatch.setattr(dex_bot, "SCAN_SOURCES", [validate("SCAN_SOURCES", "wallets")])
    monkeypatch.setattr(dex_bot, "LIVE_MODE", "quote")
    owner, mint = key(), key()
    engine = dex_bot.Engine(persist=False)
    engine._copy_trader = MagicMock()
    engine._copy_trader.watchlist.discovery_addresses.return_value = [owner]
    engine._flush_scan_events = MagicMock()
    tx = buy(owner, mint)
    assert engine.copy_webhook_tx(tx) == [(owner, mint)]
    engine.copy_webhook_tx(tx)
    assert engine.discovery.snapshot()["activity"][owner].startswith("1 tx")
    engine._copy_trader.check_wallet_atomic.assert_not_called()
    src = dex_bot.LiveSource()
    pairs = [dict(chainId=chain, baseToken=dict(address=mint), priceUsd="1",
                  pairAddress=str(liq), liquidity=dict(usd=liq), pairCreatedAt=1)
             for chain, liq in [("solana", 1), ("solana", 10), ("eth", 100)]]
    with patch.object(dex_bot, "get_json", return_value={"pairs": pairs}) as get:
        assert src.new_pools() == []
        engine.scan_wallets(src)
        engine.scan_wallets(src)
        assert get.call_count == 1 and get.call_args.args[0].endswith(mint)
    assert list(engine.watch) == ["10"]
    assert engine.watch["10"]["p"]["_via"] == "wallets"
    assert not engine.pos
    monkeypatch.setenv("HELIUS_WEBHOOK_SECRET", "")
    with patch.object(dex_bot, "_start_copy_thread") as poll:
        assert dex_bot._start_copy_source(engine) == "missing_webhook"
        poll.assert_not_called()
    monkeypatch.setattr(dex_bot, "LIVE_MODE", "live")
    assert not engine.copy_webhook_tx(buy(owner, key()))


def test_ignores_transfer_failed_old_unsigned_and_fee_only():
    owner, mint = key(), key()
    for change in (lambda t: t["meta"].update(err="failed"),
                   lambda t: t.update(blockTime=time.time()-61),
                   lambda t: t["transaction"]["message"].update(instructions=[]),
                   lambda t: t["transaction"]["message"]["header"].update(numRequiredSignatures=0),
                   lambda t: t["meta"].update(postBalances=[99995000])):
        tx = buy(owner, mint)
        change(tx)
        assert not list(wd.purchases(tx, {owner}, time.time()))


def test_sync_preserves_hook_and_checks_secret():
    k = key()
    hook = dict(webhookURL="https://example.org/helius", webhookType="raw", authHeader="s",
                transactionTypes=["Any"], accountAddresses=["old"])
    with patch.object(wd.requests, "get") as get, patch.object(wd.requests, "put") as put:
        get.return_value.status_code = put.return_value.status_code = 200
        get.return_value.json.return_value = hook
        put.return_value.json.return_value = dict(accountAddresses=[k])
        assert not helius_webhook.sync_addresses("id", "key", "wrong", [k])
        put.assert_not_called()
        assert helius_webhook.sync_addresses("id", "key", "s", [k])
        assert put.call_args.kwargs["json"] == dict(hook, accountAddresses=[k])
