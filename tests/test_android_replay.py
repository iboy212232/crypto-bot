import json
import sqlite3
import pytest
import android_api
import android_replay as ar


def test_local_only_and_read_only(tmp_path):
    path = tmp_path / "trades.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE trades(mode,arm,name,entry_ts,exit_ts,pnl_pct,source,seq)")
        db.executemany("INSERT INTO trades VALUES('PAPER','a','test',?,?,?,?,?)",
                       [(1,10,10,"bot",1),(4,6,-90,"bot",2),(11,12,100,"transfer",3)])
    db.close()
    before = path.read_bytes()
    result = json.loads(android_api.replay(str(tmp_path), '{"arm":"a","cost_bps":200}'))
    assert result["total"] == 2 and result["executed"] == 1
    assert result["balance"] == 50_400_000 and path.read_bytes() == before
    assert not (tmp_path / "shadow_wallet.sqlite3").exists()


def test_drawdown_reserve_and_invalid_amount():
    rows = [dict(entry_ts=i,exit_ts=i+1,name="test",pnl_pct=-150) for i in [1,3]]
    assert ar.simulate(rows, 50_000_000,20_000_000,5_000_000,0)["balance"] == 45_000_000
    assert ar.simulate(rows, 24_999_999,20_000_000,5_000_000,0)["executed"] == 0
    with pytest.raises(ValueError):
        ar.simulate(rows,100,0,-1,0)
