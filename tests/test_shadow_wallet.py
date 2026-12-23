import json
from unittest.mock import Mock

import pytest

import live_gate
import shadow_wallet as sw

ARMS = {k:dict(tp=.10,sl=.10,trail=.05,max_min=15) for k in ("a","b")}
SIGNAL = dict(arm="a", mint="mint", position_id="first", name="token",shadow_prediction=3)


class Quotes:
    def __init__(self):
        self.out = 5_000_000
        self.status = "OK"
        self.calls = []

    def __call__(self, src, dst, amount, **kwargs):
        self.calls.append((src,dst,amount))
        return dict(status=self.status,acceptable=True,price_impact_pct=1,
                    input_mint=src,output_mint=dst,amount_raw=amount,
                    out_amount_raw=100000 if src==sw.SOL_MINT else self.out)


@pytest.fixture
def wallet(tmp_path, monkeypatch):
    now = [1_800_000_000]
    monkeypatch.setattr(sw.time, "time", lambda:now[0])
    w=sw.Wallet(tmp_path/"wallet.db",ARMS,Quotes(),Mock(),lambda:now[0])
    w.clock=now
    sw.configure(w.path, {"revision":0,"delay_ms":0,"ata":0})
    with sw.connection(w.path,True) as db:
        db.execute("UPDATE control SET revision=0")
    return w


def state(w):
    return sw.report(w.path,w.now())


def first(w):
    return state(w)["wallets"][0]


def enter(w, **extra):
    w.enter(w.now(),dict(SIGNAL,**extra))


def test_round_trip_restart_fees_and_model(wallet):
    w=wallet
    enter(w)
    assert w.quote.calls[-1]==("mint",sw.SOL_MINT,99700)
    assert first(w)["cash"]==94_990_000
    assert state(w)["wallets"][1]["cash"]==sw.START
    after=sw.Wallet(w.path,ARMS,w.quote,w.notify,w.now)
    w.quote.out=6_000_000
    after.tick()
    assert first(w)["cash"]==100_962_000
    assert first(w)["accuracy"]==1 and first(w)["predicted"]==1
    assert first(w)["net"]==962000
    assert first(w)["curve"]==[sw.START,100962000]
    assert state(w)["history"][0]["reason"]=="TP"
    assert state(w)["history"][0]["mint"]
    enter(w)
    assert len(w.quote.calls)==3
    assert w.notify.call_count==2


@pytest.mark.parametrize("reason",["SL","Trailing","Czas"])
def test_exit_during_pause(wallet,reason):
    w=wallet
    enter(w)
    sw.configure(w.path,{"mode":"paused"})
    if reason=="SL":
        w.quote.out=4_000_000
    if reason=="Trailing":
        w.quote.out=5_450_000
        w.tick()
        w.quote.out=5_100_000
    if reason=="Czas":
        w.clock[0]+=901
    w.tick()
    assert state(w)["history"][0]["reason"]==reason
    enter(w,position_id="next")
    assert not first(w)["position"]


def test_stop_during_quote(wallet):
    w=wallet
    quote=w.quote
    def pause(*args,**kwargs):
        sw.configure(w.path,{"mode":"paused"})
        return quote(*args,**kwargs)
    w.quote=pause
    enter(w)
    assert first(w)["cash"]==sw.START and not first(w)["position"]


def test_queued_signal_does_not_survive_pause_and_resume(wallet):
    wallet.submit(SIGNAL)
    wallet.clock[0] += 1
    sw.configure(wallet.path,{"mode":"paused"})
    sw.configure(wallet.path,{"mode":"shadow","revision":1})
    wallet.enter(*wallet.inbox.get_nowait())
    assert not wallet.quote.calls


def test_missing_exit_does_not_close_or_duplicate_alert(wallet):
    w=wallet
    enter(w)
    w.quote.status="STALE"
    for _ in range(4):
        w.tick()
    assert first(w)["position"]["failed"]==4
    assert w.notify.call_count==2
    assert not state(w)["history"]
    w.quote.status="OK"
    w.quote.out=4_000_000
    w.tick()
    assert first(w)["n"]==1


@pytest.mark.parametrize("key",["loss","daily","drawdown"])
def test_limit_and_day_change(wallet,key):
    w=wallet
    sw.configure(w.path,{"revision":0,key:500000})
    enter(w)
    w.quote.out=4000000
    w.tick()
    assert first(w)["block"]
    w.clock[0]+=86400
    assert bool(first(w)["block"])==(key!="daily")


@pytest.mark.parametrize("bad",[{"mode":"live"},{"mode":"shadow","revision":5},
                                {"amount":True},{"fee":-1},{"reserve":100000000},
                                {"amount":0},{"slip_bps":1001},{"LIVE_CONFIRM":"YES"}])
def test_config_rejects_bad_values(wallet,bad):
    with pytest.raises(ValueError):
        sw.configure(wallet.path,{"revision":0,**bad})
    assert state(wallet)["revision"]==0


def test_bad_entry_no_debit(wallet):
    w=wallet
    w.quote.out=3000000
    enter(w)
    w.quote.status="STALE"
    enter(w)
    assert first(w)["skipped"]==2 and first(w)["cash"]==sw.START


def test_heartbeat_does_not_count_downtime_or_paper(wallet):
    w=wallet
    for delay in (0,10,3600,15):
        w.clock[0]+=delay
        w.tick()
    assert state(w)["seconds"]==25
    sw.configure(w.path,{"mode":"paper","revision":0})
    w.tick()
    w.clock[0]+=12
    w.tick()
    enter(w)
    assert state(w)["seconds"]==25 and not w.quote.calls


def test_emergency_stop_survives_reload(tmp_path,monkeypatch):
    monkeypatch.setenv("DEX_STATE_FILE",str(tmp_path/"state.json"))
    monkeypatch.setattr(live_gate,"LIVE_ENTRIES_APPROVED",True)
    assert live_gate.live_entries_allowed()
    live_gate.stop_file().touch()
    assert not live_gate.live_entries_allowed()


def test_http_controls_are_separate_from_live(wallet, monkeypatch):
    from gui import app
    from io import BytesIO

    monkeypatch.setattr(app.shadow_wallet, "database", lambda _: wallet.path)
    monkeypatch.setattr(app, "GUI_AUTH_TOKEN", "")
    req = object.__new__(app.Handler)
    req.client_address = ("127.0.0.1",12345)
    req.path = "/api/shadow-wallet"
    req.headers = {"Host":"localhost","X-GUI":"1"}
    req._json = Mock()
    req.do_GET()
    assert req._json.call_args.args[0]["wallets"][0]["cash"] == sw.START
    for mode in ("live","paused"):
        raw=json.dumps({"mode":mode}).encode()
        req.headers["Content-Length"]=str(len(raw))
        req.rfile=BytesIO(raw)
        req.do_POST()
        assert req._json.call_args.args[0]["ok"] == (mode=="paused")
    assert state(wallet)["config"]["mode"]=="paused"
    req.path="/api/live-buys/stop"
    monkeypatch.setenv("DEX_STATE_FILE",str(wallet.path.with_name("state.json")))
    req.do_POST()
    assert req._json.call_args.args[1] == 403
    assert not live_gate.emergency_stopped()
    monkeypatch.setattr(app,"GUI_AUTH_TOKEN","example")
    req.headers["Authorization"]="Bearer example"
    req.do_POST()
    assert live_gate.emergency_stopped()


def test_dynamic_fee_and_rent_refund_with_delayed_fill(wallet):
    w = wallet
    w.sampler = Mock()
    w.sampler.priority.return_value = 40_000
    w.sampler.rent.return_value = 800_000
    def advance(seconds):
        w.clock[0] += seconds
        if w.quote.out == 6_000_000:
            w.quote.out = 5_200_000
    w.sleep = advance
    sw.configure(w.path, {"revision":0, "ata":1,"delay_ms":1500, "tip":1000, "failed":1})
    enter(w)
    p = first(w)["position"]
    assert p["entry_ms"] == 1500
    assert first(w)["cash"] == sw.START - 5_016_000 - 800_000
    assert first(w)["equity"] == sw.START - 5_016_000 + p["mark"]
    w.quote.out = 6_000_000
    w.tick()
    trade = state(w)["history"][0]
    c = trade["costs"]
    assert trade["exit_ms"] == 1500
    assert trade["reason"] == "TP"
    assert trade["proceeds"] == 5_200_000 * 9970 // 10000 - 16000 - 5000 - 15000
    assert c["priority"] == 20_000 and c["base"] == 10000
    assert c["locked"] == 800_000 and c["tips"] == 2000 and c["failed"] == 15_000
    assert c["total"] == sum(c[k] for k in ("slip","base","priority","close","failed","tips"))
    assert first(w)["net"] == first(w)["gross"] - first(w)["expenses"]
    assert first(w)["cash"] == sw.START + first(w)["net"]


def test_reject_costly_roundtrip_and_missing_deposit(wallet):
    w = wallet
    sw.configure(w.path, {"revision":0,"max_cost_bps":50})
    enter(w)
    assert "Koszt cyklu" in first(w)["note"]
    assert first(w)["cash"] == sw.START
    sw.configure(w.path, {"revision":1,"max_cost_bps":500,"ata":1})
    w.sampler = Mock()
    w.sampler.priority.return_value = None
    w.sampler.rent.return_value = None
    enter(w)
    assert first(w)["position"] is None
    w.sampler.rent.return_value = 90_000_000
    enter(w)
    assert "rezerwę" in first(w)["note"]


def test_missing_delayed_exit_keeps_trigger_on_restart(wallet):
    w = wallet
    sw.configure(w.path, {"revision":0,"delay_ms":500})
    w.sleep = Mock()
    enter(w)
    w.quote.out = 4_000_000
    w.sleep = lambda seconds: setattr(w.quote,"status","STALE")
    w.tick()
    assert first(w)["position"]["pending"] == "SL"
    after = sw.Wallet(w.path, ARMS, Quotes(), w.notify, w.now)
    after.tick()
    assert state(after)["history"][0]["reason"] == "SL"


def test_fee_sources_and_cache(monkeypatch):
    from shadow_costs import FeeSampler, side
    now = [0]
    rpc = FeeSampler(now=lambda:now[0])
    fetch = Mock(return_value=[{"prioritizationFee":p} for p in (200, 400, 0, 100)])
    monkeypatch.setattr(rpc,"fetch",fetch)
    assert rpc.priority() == rpc.priority() == 200
    assert fetch.call_count == 1
    assert side({},sw.DEFAULTS,rpc)["priority"] == 50
    assert side({"prioritization_fee_lamports":1234},sw.DEFAULTS,rpc)["priority"] == 1234
    now[0] += 31
    fetch.return_value = []
    assert side({},sw.DEFAULTS,rpc)["total"] == 10000
    assert fetch.call_count == 2


def test_legacy_config_and_open_position(wallet):
    w = wallet
    enter(w)
    old = first(w)["position"]
    for k in ("buy","quoted_qty","costs"):
        old.pop(k)
    for k in ("cu","delay_ms","tip","failed","ata","close_fee","max_cost_bps"):
        old["cfg"].pop(k)
    with sw.connection(w.path,True) as db:
        db.execute("UPDATE accounts SET position=? WHERE arm='a'",(json.dumps(old),))
        db.execute("UPDATE control SET config=?",(json.dumps(old["cfg"]),))
    assert state(w)["config"]["max_cost_bps"] == 500
    w.quote.out = 6_000_000
    w.tick()
    assert first(w)["net"] == 962000 and first(w)["modeled"] == 0
    assert state(w)["history"][0]["costs"] is None
