import sqlite3

from ml.gecko_history import collect, prepare, windows
from ml.wallet_pairs import pairs


def test_window_coverage():
    events = [("m", t, "a") for t in (4000, 4001, 49480, 51200, 54000, 400000)]
    jobs = list(windows(events))
    assert all(0 < stop - start <= 60000 for _, start, stop, _, _ in jobs)
    for _, t, _ in events:
        assert any(
            start <= t - 3600 and t + 10800 < stop for _, start, stop, _, _ in jobs
        )


def test_resume_and_candle_cache():
    class Fake:
        def dex(self, mint):
            return []

        calls = 0

        def get(self, path):
            if path.endswith("/pools"):
                self.calls += 1
                return [{"attributes": {"address": "pool"}}]
            return {
                "attributes": {
                    "ohlcv_list": [[0, 1, 1, 1, 1, 1], [4020, 1, 2, 1, 1, 0]]
                }
            }

    fake = Fake()
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE trades(mint,ts,wallet)")
    db.execute("INSERT INTO trades VALUES('m',4000,'w')")
    for _ in range(2):
        prepare(db, db)
        assert collect(db, fake, "m", 360, 14820) == ("data", "pool", 1)
    assert fake.calls == 1
    assert db.execute("SELECT count(*) FROM candles").fetchone()[0] == 1


def test_direction_ignores_ties_and_future():
    entries = [
        {"wallet": w, "mint": i, "ts": i * 86400 + offset}
        for i in range(14)
        for w, offset in [("z", 0), ("a", 3 if i < 10 else 0)]
    ]
    (row,) = pairs(entries, 10 * 86400)
    assert row["a"] == "z" and row["early_a_first"] == 10
    assert row["later_same_second"] == 4 and row["later_a_first"] == 0


def test_compare_only_same_quote_and_exact_entry():
    from ml.wallet_pairs import price_gaps

    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE trades(wallet,mint,ts,quote,price,sig,side);
        CREATE TABLE signatures(addr,sig,slot);
        INSERT INTO trades VALUES ('a','m',1,'SOL',2,'x','buy'),
          ('b','m',4,'SOL',3,'y','buy'), ('b','m',8,'SOL',6,'z','buy'),
          ('a','n',1,'USDC',2,'w','buy'),('b','n',5,'SOL',2,'v','buy');
    """)
    entries = [
        {"wallet": w, "mint": m, "ts": t}
        for w, m, t in db.execute("select wallet,mint,ts from trades where ts<8")
    ]
    rows = [{"a": "a", "b": "b"}]
    positions = [
        {
            "wallet": w,
            "mint": "m",
            "start": t,
            "quote": "SOL",
            "end": t + 2,
            "gross": v,
            "status": "matched",
        }
        for w, t, v in [("a", 1, 1), ("b", 4, -1)]
    ]
    price_gaps(rows, entries, db, positions)
    row = rows[0]
    assert row["comparable"] == 1 and row["same_slot"] == 0
    assert row["median_gap_pct"] == 50 and row["a_closed_by_b_entry"] == 1
    assert row["a_positive"] == 1 and row["b_positive"] == 0


def hybrid_db():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE trades(mint,ts,wallet)")
    db.execute("INSERT INTO trades VALUES('m',4000,'w')")
    prepare(db, db)
    return db


def test_dex_lookup_cached_and_old_pool_preferred(monkeypatch):
    from ml.gecko_history import Client

    db = hybrid_db()
    calls = []

    def request(kind, url):
        calls.append(kind)
        if kind == "dex":
            return [
                {
                    "chainId": "solana",
                    "baseToken": {"address": "m"},
                    "quoteToken": {"address": "q"},
                    "pairAddress": name,
                    "pairCreatedAt": ts * 1000,
                    "liquidity": {"usd": liq},
                }
                for name, ts, liq in [
                    ("late", 15000, 100),
                    ("old", 3000, 10),
                    ("recent", 5000, 50),
                ]
            ]
        assert "pools/old/" in url
        return {"data": {"attributes": {"ohlcv_list": [[4020, 1, 1, 1, 1, 1]]}}}

    client = Client(db)
    monkeypatch.setattr(client, "request", request)
    for _ in range(2):
        assert collect(db, client, "m", 360, 14820) == ("data", "old", 1)
    assert calls == ["dex", "candles", "candles"]


def test_empty_dex_pool_deduplicated_in_gecko_fallback():
    class Fake:
        def dex(self, mint):
            return [["missing", 0]]

        def get(self, path):
            if path.endswith("/pools"):
                return [{"attributes": {"address": p}} for p in ("missing", "good")]
            calls.append(path.split("/")[1])
            rows = [] if calls[-1] == "missing" else [[4020, 1, 1, 1, 1, 0]]
            return {"attributes": {"ohlcv_list": rows}}

    calls = []
    db = hybrid_db()
    for _ in range(2):
        assert collect(db, Fake(), "m", 360, 14820) == ("data", "good", 1)
    assert calls == ["missing", "good", "good"]


def test_rate_limit_survives_restart(monkeypatch):
    import pytest

    from ml import gecko_history as g

    db = hybrid_db()
    waits = []
    monkeypatch.setattr(g.time, "sleep", waits.append)
    monkeypatch.setattr(g.time, "time", lambda: 1000)

    def limited(req, timeout):
        raise g.urllib.error.HTTPError(
            req.full_url, 429, "limit", {"Retry-After": "155"}, None
        )

    monkeypatch.setattr(g.urllib.request, "urlopen", limited)
    for _ in range(2):
        with pytest.raises(g.urllib.error.HTTPError):
            g.Client(db).get("pools/x/ohlcv/minute")
    assert waits == [0, 155]
    assert db.execute("SELECT kind,status,n FROM requests").fetchone() == (
        "candles",
        429,
        2,
    )
    assert db.execute("SELECT count(*) FROM misses").fetchone() == (0,)


def test_existing_gecko_pool_survives_upgrade():
    class OldCache:
        def get(self, path):
            assert path.startswith("pools/known/ohlcv/")
            return {"attributes": {"ohlcv_list": [[4020, 1, 1, 1, 1, 2]]}}

    db = hybrid_db()
    db.execute("""INSERT INTO pools VALUES ('m','[["known",10]]')""")
    prepare(db, None)
    assert collect(db, OldCache(), "m", 360, 14820) == ("data", "known", 1)
    assert db.execute("SELECT count(*) FROM jobs").fetchone() == (1,)


def test_http_date_and_distinct_provider_gates(monkeypatch):
    from ml import gecko_history as g

    db = hybrid_db()
    monkeypatch.setattr(g.time, "time", lambda: 1000)
    assert g.retry_seconds("Thu, 01 Jan 1970 00:20:00 GMT") == 200
    db.execute("INSERT INTO limits VALUES ('gecko',1900,60,1)")
    waits = []
    monkeypatch.setattr(g.time, "sleep", waits.append)
    from io import BytesIO

    response = BytesIO(b"[]")
    response.status = 200
    monkeypatch.setattr(g.urllib.request, "urlopen", lambda req, timeout: response)
    assert g.Client(db).dex("m") == []
    assert waits == [0]
    assert db.execute("SELECT ready FROM limits WHERE provider='gecko'").fetchone() == (
        1900,
    )


def test_api_selection(monkeypatch, tmp_path):
    from gui import candle_control
    from ml import gecko_history as g

    path = tmp_path / "source"
    monkeypatch.setattr(candle_control, "SOURCE", path)
    assert g.read_source(path) == "auto"
    assert not candle_control.execute("other")["ok"]
    calls = []

    class Fake:
        def dex(self, mint):
            calls.append("dex")
            return []

        def get(self, url):
            calls.append("gecko")
            return []

    monkeypatch.setattr(g.gmgn, "available", lambda: True)
    monkeypatch.setattr(g.gmgn, "candles", lambda *a: calls.append("gmgn") or [])
    for mode, expected in [
        ("auto", ["gmgn", "dex", "gecko"]),
        ("gmgn", ["gmgn"]),
        ("gecko", ["gecko"]),
        ("hybrid", ["dex", "gecko"]),
    ]:
        calls.clear()
        assert candle_control.execute(mode)["ok"]
        client = Fake()
        client.mode = g.read_source(path)
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE trades(mint,ts,wallet)")
        prepare(db, db)
        g.collect_window(db, client, "mint", 0, 60)
        assert calls == expected
        db.close()
