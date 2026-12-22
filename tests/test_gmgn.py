import io
import json
import sqlite3
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

import gmgn
from gui import app
from ml import gecko_history as history

MINT = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
TS = 1794945240


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setenv("GMGN_ENABLED", "true")
    monkeypatch.delenv("GMGN_API_KEY", raising=False)
    monkeypatch.setattr(gmgn, "_ready", 0)


@pytest.mark.parametrize("key", ["", "my-demo-api-key"])
def test_keys_and_real_wire_format(monkeypatch, key):
    monkeypatch.setenv("GMGN_API_KEY", key)

    def opener(req, timeout):
        assert req.get_header("X-apikey") == (key or gmgn.DEMO)
        assert req.get_header("X-apikey") not in req.full_url
        query = parse_qs(urlsplit(req.full_url).query)
        assert query["from"] == [str(TS * 1000)]
        assert query["to"] == [str((TS + 120) * 1000 - 1)]
        assert query["limit"] == ["1000"]
        bars = [
            {
                "time": t * 1000,
                "open": "1",
                "high": "3",
                "low": "1",
                "close": "2",
                "volume": "20",
                "amount": "10",
            }
            for t in (TS + 60, TS, TS, TS + 120)
        ]
        return io.BytesIO(json.dumps({"code": 0, "data": {"list": bars}}).encode())

    monkeypatch.setattr(
        gmgn.urllib.request,
        "build_opener",
        lambda *a: type("Opener", (), {"open": staticmethod(opener)})(),
    )
    assert gmgn.candles(MINT, TS, TS + 120) == [
        [TS, 1, 3, 1, 2, 20],
        [TS + 60, 1, 3, 1, 2, 20],
    ]


def test_demo_off_and_rate_limit(monkeypatch):
    monkeypatch.setenv("GMGN_ENABLED", "false")
    assert gmgn.trending() == []
    monkeypatch.setenv("GMGN_ENABLED", "true")

    def denied(self, req, timeout):
        raise urllib.error.HTTPError(
            req.full_url, 429, "", {"Retry-After": "123"}, None
        )

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", denied)
    with pytest.raises(gmgn.Unavailable) as error:
        gmgn.candles(MINT, TS, TS + 60)
    assert error.value.wait == 123
    with pytest.raises(gmgn.Unavailable) as error:
        gmgn.candles(MINT, TS, TS + 60)
    assert error.value.status == "cooldown"


def test_chart_cache(monkeypatch):
    monkeypatch.setattr(app, "_OHLCV_CACHE", {})
    calls = []

    def chart(*a, **kw):
        calls.append(a)
        return [[TS, 1, 1, 1, 1, 10]]

    monkeypatch.setattr(gmgn, "candles", chart)
    for _ in range(2):
        assert app.fetch_ohlcv(mint=MINT, before=TS + 60)["source"] == "gmgn"
    assert len(calls) == 1


def test_collector_and_fallback(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE trades(mint,ts,wallet)")
    history.prepare(db, db)
    monkeypatch.setattr(gmgn, "candles", lambda *a: [[TS, 1, 1, 1, 1, 10]])
    assert history.collect_window(db, None, MINT, TS, TS + 60) == ("data", "gmgn", 1)
    assert db.execute("select volume_usd from candles").fetchone() == (10,)
    db.execute("delete from limits")
    monkeypatch.setattr(gmgn, "candles", lambda *a: [])
    monkeypatch.setattr(history, "collect", lambda *a: ("data", "gecko-pool", 2))
    assert history.collect_window(db, None, MINT, TS, TS + 60) == (
        "data",
        "gecko-pool",
        2,
    )


def test_scanner(monkeypatch):
    import dex_bot
    from settings_admin import validate

    assert validate("SCAN_SOURCES", "gmgn,geckoterminal")
    monkeypatch.setattr(dex_bot, "SCAN_SOURCES", ["gmgn"])
    monkeypatch.setattr(
        gmgn,
        "_request",
        lambda *a, **kw: {"data": {"rank": [{"address": MINT, "chain": "sol"}]}},
    )
    src = dex_bot.LiveSource()
    monkeypatch.setattr(
        src, "_ds_tokens", lambda mints, via: [{"mint": m, "_via": via} for m in mints]
    )
    assert src.new_pools() == [{"mint": MINT, "_via": "gmgn"}]
