from unittest.mock import patch

import dex_bot
import token_intel as ti
from settings_admin import SettingsError, validate


def _pair(mint, liq, pool=None):
    return {"pairAddress": pool or "P" + mint, "baseToken": {"address": mint, "name": mint},
            "quoteToken": {}, "priceUsd": "1", "liquidity": {"usd": liq}, "pairCreatedAt": 1}


def _run(sources, ds_pairs=()):
    with patch.object(dex_bot, "SCAN_SOURCES", sources), \
         patch.object(dex_bot.LiveSource, "_gt_new_pools", lambda s: [{"pool": "G", "mint": "GM", "_source": "geckoterminal"}]), \
         patch.object(dex_bot, "get_json", lambda url, *a, **k: (
             [{"chainId": "solana", "tokenAddress": "BM"}] if "boosts" in url else {"pairs": list(ds_pairs)})):
        return dex_bot.LiveSource().new_pools()


def test_default_sources_keep_old_behaviour():
    assert dex_bot.SCAN_SOURCES == ["geckoterminal", "gmgn", "dexscreener_boosts"]
    with patch.object(dex_bot.LiveSource, "_gmgn_pools", lambda s: [{"pool": "X", "mint": "XM", "_source": "dexscreener"}]):
        out = _run(dex_bot.SCAN_SOURCES, [_pair("BM", 5)])
    assert [p["mint"] for p in out] == ["GM", "XM", "BM"]


def test_pumpportal_source_only_when_selected_and_tagged():
    ti._cands[ti._SRC_MIG].clear()
    ti.add_candidate(ti._SRC_MIG, "MM")
    ds = [_pair("MM", 100, "small"), _pair("MM", 9000, "main")]
    assert [p["mint"] for p in _run(["geckoterminal"], ds)] == ["GM"]
    out = _run(["pumpportal_migration"], ds)
    assert [(p["pool"], p["_via"]) for p in out] == [("main", "pumpportal_migration")]  # główna pula, bez duplikatu


def test_scan_sources_setting_validation():
    assert validate("SCAN_SOURCES", "geckoterminal,pumpportal_migration")
    for bad in ("", "foo", "geckoterminal,", "pumpportal_stream"):
        try:
            validate("SCAN_SOURCES", bad)
        except SettingsError:
            continue
        raise AssertionError(bad)
