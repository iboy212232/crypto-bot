import json
import sqlite3
from unittest.mock import patch, Mock

import pytest

import android_metrics
import android_replay
import android_settings as settings
import shadow_wallet as sw
from tests.test_android_api import call, save


def test_mobile_strategy_settings(tmp_path):
    payload = dict(use_momentum_fast=False, phone_sl="7", phone_minutes="12",
                   hour_from="22",hour_until="5",min_buyers="8")
    assert call(str(tmp_path),save(payload))["ok"]
    cfg = call(str(tmp_path),"android_api.config(d)")
    for field,value in payload.items():
        assert cfg[field] == value
    assert not call(str(tmp_path),save(dict(phone_sl=100)))["ok"]
    assert not call(str(tmp_path),save(dict(hour_from=5)))["ok"]


def test_schedule_and_rules():
    assert settings.active(23,22,6) and settings.active(0,22,6)
    assert not settings.active(6,22,6)
    assert settings.active(15,0,24)
    arms = {"a":dict(sl=.2,tp=.1)}
    settings.apply_rules(arms,dict(PHONE_SL="7",PHONE_TP="0"))
    assert arms["a"] == dict(sl=.07,tp=.1)


def test_reports_do_not_pair_by_symbol(tmp_path):
    dbpath = tmp_path / "shadow_wallet.sqlite3"
    sw.initialize(dbpath,["a"])
    costs=dict(gross=19,total=9,priority=4,base=5,locked=1000)
    with sw.connection(dbpath,True) as db:
        for i,pnl in enumerate((10,-4)):
            db.execute("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (str(i),"a","same","mint",1,5+i,100,100+pnl,110 if i==0 else 106,
                        "test",1,json.dumps(dict(costs=costs)) if not i else "{}"))
    with sqlite3.connect(tmp_path/"trades.sqlite3") as ledger:
        ledger.execute("CREATE TABLE trades(trade_id,position_id,mode,source)")
        ledger.execute("INSERT INTO trades VALUES ('t','0','PAPER','bot')")
    ledger.close()
    assert android_metrics.paired(tmp_path,"x") is None
    assert android_metrics.paired(tmp_path,"t")["proceeds"]==110
    stats=android_metrics.performance(tmp_path,10)["a"]
    assert stats["costs"]["total"]==9 and stats["modeled"]==1
    assert stats["net"]==6 and stats["drawdown"]==4
    assert stats["accuracy"][-1][1]==50
    assert not android_metrics.performance(tmp_path, 31*86400)


def test_read_only_probes_do_not_include_endpoints():
    ok = Mock(status_code=200)
    ok.json.return_value={"result":"ok"}
    with patch("requests.post",return_value=ok), patch("requests.get",return_value=Mock(status_code=429)):
        checks=settings.check_services("https://rpc.invalid/hidden")
    assert checks[0]["ok"] and not any(c["ok"] for c in checks[1:])
    assert "hidden" not in json.dumps(checks)


def test_replay_period_and_comparison(tmp_path):
    with sqlite3.connect(tmp_path/"trades.sqlite3") as db:
        db.execute("CREATE TABLE trades(mode,arm,name,entry_ts,exit_ts,pnl_pct,source,seq)")
        db.execute("INSERT INTO trades VALUES ('PAPER','a','test',1,5,10,'bot',1)")
    db.close()
    with patch("android_replay.time.time",return_value=200000):
        result=android_replay.run(tmp_path,dict(days=7,arm="a",cost_bps=200))
        assert result["baseline"]-result["net"]==result["costs"]==100000
        assert android_replay.run(tmp_path,dict(days=1,arm="a"))["total"]==0
        with pytest.raises(ValueError):
            android_replay.run(tmp_path,dict(days=-1,arm="a"))
