import json
from unittest.mock import Mock, patch

import pytest

from ml.solscan.history import ApiError, Solscan, collect, database, swap, wallet_file
from ml.solscan.learn import examples, learn, minute_bars

MINT = "2AtFkEamLgK9ByuFX5XmG7WHZ9CVLFC6pxhWpfYkL1KZ"
WALLET = "2pUUZYtokRgDV2YzL6M5pjb1jyoHE367yU1sdQ7ac3ea"
SOL = "So11111111111111111111111111111111111111112"
END = 1800000000


def row(i=0, sell=False):
    a, b = (SOL, 9, (10 + i % 7) * 10**8), (MINT, 6, 2_000_000)
    if sell:
        a, b = b, a
    return dict(block_time=END - 360*60 + 60*i, trans_id=str(i), from_address=WALLET,
                activity_type="ACTIVITY_TOKEN_SWAP",
                routers=dict(token1=a[0], token1_decimals=a[1], amount1=a[2],
                             token2=b[0], token2_decimals=b[1], amount2=b[2]))


def test_normalization():
    assert swap(row())[5:] == ("buy", 2, 1, .5)
    assert swap(row(sell=True))[5:] == ("sell", 2, 1, .5)
    assert swap(dict(row(), activity_type="ADD_LIQUIDITY")) is None


def test_training_resume_and_holdout(tmp_path):
    api = Mock()
    api.get.side_effect = [[row(i, i%2) for i in range(100)],
                           [row(i, i%2) for i in range(100, 200)], [row(199, True), row(200)]]
    opts = dict(token=MINT, end=END, hours=6, limit=1)
    path = tmp_path / "events.db"
    db = database(path)
    stats = collect(db, api, budget=2, **opts)
    assert stats == {"requests": 2, "added": 200, "unfinished": 1}
    db.close()
    db = database(path)
    assert collect(db, api, budget=2, **opts)["added"] == 1
    assert api.get.call_args.kwargs["page"] == 3
    assert api.get.call_args.kwargs["to_time"] == END - 1
    bars = examples(minute_bars(db, MINT, "SOL"))
    assert len(bars) == 197
    assert bars.target_return.isna().sum() == 5
    report = learn(db, tmp_path)
    assert len((tmp_path/"minutes.csv").read_text().splitlines()) == 202
    assert report["status"] == "trained"
    assert report["train"] + report["test"] + 5 == report["samples"]
    assert 0 <= report["brier"] <= 1
    model = json.loads((tmp_path/"report.json").read_text())
    assert len(model["weights"]) == len(model["features"])
    assert 0 <= model["latest"][0]["prob_up"] <= 1
    db.close()


def test_gap_never_bridged(tmp_path):
    db = database(tmp_path / "gap.db")
    api = Mock()
    api.get.return_value = [row(i) for i in range(16) if i != 7]
    collect(db, api, end=END, hours=6, budget=2, limit=1, token=MINT)
    bars = examples(minute_bars(db, MINT, "SOL"))
    assert bars.target_return.isna().all()
    assert len(bars) == 7
    assert learn(db, tmp_path)["status"] == "waiting_for_100_samples"
    db.close()


def test_wallets_and_trending(tmp_path):
    path = tmp_path / "axiom.txt"
    path.write_text(json.dumps([{"trackedWalletAddress":WALLET}]*2))
    assert wallet_file(path) == [WALLET]
    db = database(tmp_path / "test.db")
    api = Mock()
    api.get.side_effect = [[row(), row(1, True)], [row(), row(1, True)]]
    collect(db, api, end=END, hours=6, budget=2, limit=1, wallets=wallet_file(path))
    assert [c.args[0] for c in api.get.call_args_list] == ["account/defi/activities", "token/defi/activities"]
    assert db.execute("SELECT count(*) FROM discoveries").fetchone()[0] == 1
    api.get.side_effect = [[{"address":MINT}], []]
    collect(db, api, end=END+60, hours=6, budget=2, limit=1)
    assert api.get.call_args_list[-2].args[0] == "token/trending"
    assert api.get.call_args.kwargs["from_time"] == END
    db.close()


def test_invalid_page_and_limit(tmp_path):
    db = database(tmp_path / "test.db")
    api = Mock()
    api.get.return_value = [row(), dict(row(), routers=None)]
    with pytest.raises(ApiError):
        collect(db, api, end=END, hours=6, budget=2, limit=1, token=MINT)
    assert db.execute("SELECT count(*) FROM trades").fetchone()[0] == 0
    assert db.execute("SELECT page FROM jobs").fetchone()[0] == 1
    with patch("ml.solscan.history.requests.get") as get:
        get.return_value.status_code = 429
        with pytest.raises(ApiError) as err:
            Solscan("secret").get("token/trending")
        assert err.value.retry and "secret" not in str(err.value)
        assert not get.call_args.kwargs["allow_redirects"]
    db.close()
