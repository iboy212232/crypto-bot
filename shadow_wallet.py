"""Forward test. Separate virtual SOL accounts; only a quote function is injected."""
import json
import logging
import math
import queue
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from shadow import SOL_MINT
from shadow_costs import FeeSampler, side, exit_costs

SOL = 1_000_000_000
START = 100_000_000
DEFAULTS = dict(mode="shadow", amount=5_000_000, reserve=20_000_000,
                daily=5_000_000, loss=10_000_000, drawdown=5_000_000,
                position_loss=2_000_000, slip_bps=30, fee=10_000,
                cu=250_000, ata=1, close_fee=5000, delay_ms=1500,
                max_cost_bps=500, tip=0, failed=0)
LOG = logging.getLogger(__name__)


def database(state_file):
    return Path(state_file).with_name("shadow_wallet.sqlite3")


@contextmanager
def connection(path, write=False):
    db = sqlite3.connect(path if write else Path(path).resolve().as_uri() + "?mode=ro",
                         uri=not write, timeout=3)
    db.row_factory = sqlite3.Row
    try:
        try:
            db.execute("SELECT json_extract('{}', '$.costs.total')")
        except sqlite3.OperationalError:
            def extract(raw, key):
                obj = json.loads(raw)
                for component in key.split(".")[1:]:
                    obj = obj.get(component) if isinstance(obj, dict) else None
                return obj
            db.create_function("json_extract", 2, extract)
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
    finally:
        db.close()


def initialize(path, arms, *, mode="shadow"):
    with connection(path, True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS control(
            id INTEGER PRIMARY KEY, config TEXT, revision INTEGER, heartbeat REAL, seconds REAL,
            changed REAL)""")
        db.execute("INSERT OR IGNORE INTO control VALUES(1,?,0,0,0,0)", (json.dumps(dict(DEFAULTS, mode=mode)),))
        db.execute("""CREATE TABLE IF NOT EXISTS accounts(
            arm TEXT PRIMARY KEY, cash INTEGER, high INTEGER, day TEXT, daily INTEGER,
            position TEXT, note TEXT, skipped INTEGER)""")
        db.executemany("INSERT OR IGNORE INTO accounts VALUES(?,?,?,'',0,NULL,'',0)",
                       [(arm, START, START) for arm in arms])
        db.execute("""CREATE TABLE IF NOT EXISTS trades(
            id TEXT PRIMARY KEY, arm TEXT, name TEXT, mint TEXT, opened REAL, closed REAL,
            cost INTEGER, proceeds INTEGER, balance INTEGER, reason TEXT, prediction REAL,
            details TEXT)""")
        db.execute("CREATE INDEX IF NOT EXISTS arm_closed ON trades(arm,closed)")


def control(db):
    row = db.execute("SELECT * FROM control WHERE id=1").fetchone()
    return {**DEFAULTS, **json.loads(row["config"])}, row


def configure(path, data):
    if not isinstance(data, dict) or set(data) - (set(DEFAULTS) | {"revision"}):
        raise ValueError("Nieznane ustawienie")
    with connection(path, True) as db:
        cfg, row = control(db)
        if data.get("revision") != row["revision"] and data != {"mode": "paused"}:
            raise ValueError("Ustawienia zmieniono w innym oknie. Odśwież panel.")
        cfg.update({k:v for k,v in data.items() if k != "revision"})
        if cfg["mode"] not in ("paper", "paused", "shadow"):
            raise ValueError("Ten przełącznik nie uruchamia prawdziwego handlu")
        for key in DEFAULTS.keys() - {"mode"}:
            low = 0 if key in ("slip_bps", "reserve", "ata", "close_fee", "delay_ms", "tip", "failed") else 1
            high = {"fee": 1_000_000, "slip_bps": 1000, "amount": 20_000_000,
                    "cu": 1_400_000, "ata": 1, "close_fee": 1_000_000, "delay_ms": 5000,
                    "max_cost_bps": 800, "tip": 1_000_000, "failed": 3}.get(key, START)
            if type(cfg[key]) is not int or not low <= cfg[key] <= high:
                raise ValueError("Wartość poza zakresem: " + key)
        if cfg["reserve"] + cfg["amount"] + 2 * (cfg["fee"] + cfg["tip"]) > START:
            raise ValueError("Zakup, opłaty i rezerwa przekraczają 0,1 SOL")
        db.execute("UPDATE control SET config=?,revision=revision+1,changed=?",
                   (json.dumps(cfg), time.time()))


def today(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def blocked(account, cfg, now):
    if account["position"]:
        return "Otwarta pozycja"
    if START - account["cash"] >= cfg["loss"]:
        return "Limit łączny"
    if account["high"] - account["cash"] >= cfg["drawdown"]:
        return "Spadek od szczytu"
    if account["day"] == today(now) and account["daily"] >= cfg["daily"]:
        return "Limit dzienny"
    if account["cash"] < cfg["amount"] + cfg["reserve"] + 2 * (5000 + cfg["tip"]):
        return "Rezerwa SOL"
    return ""


def account(db, arm):
    return db.execute("SELECT * FROM accounts WHERE arm=?", (arm,)).fetchone()


def get_quote(quote, src, dst, amount, entry=False, fresh=False):
    q = quote(src, dst, amount, max_age_sec=8, fresh=fresh)
    if q.get("status") != "OK" or not q.get("acceptable") or q.get("quote_age_ms", 0) > 8000:
        raise ValueError("Brak świeżej wyceny")
    if (q.get("input_mint"), q.get("output_mint"), q.get("amount_raw")) != (src, dst, amount):
        raise ValueError("Niezgodna para lub ilość")
    impact = q.get("price_impact_pct")
    if entry and (impact is None or not abs(float(impact)) <= 10):
        raise ValueError("Brak danych lub nadmierny wpływ na cenę")
    if int(q["out_amount_raw"]) <= 0:
        raise ValueError("Brak trasy")
    return q


class Wallet:
    def __init__(self, path, arms, quote, notify, now=time.time, *, sampler=None, sleep=time.sleep):
        self.path, self.arms, self.quote = path, arms, quote
        self.notify, self.now = notify, now
        self.sampler, self.sleep = sampler, sleep
        self.inbox = queue.Queue(maxsize=32)
        initialize(path, arms)

    def submit(self, pos):
        try:
            self.inbox.put_nowait((self.now(), dict(pos)))
        except queue.Full:
            LOG.warning("SHADOW: kolejka sygnałów pełna")

    def skip(self, arm, reason):
        with connection(self.path, True) as db:
            db.execute("UPDATE accounts SET note=?,skipped=skipped+1 WHERE arm=?", (reason, arm))

    def enter(self, queued, signal):
        arm, mint, uid = signal["arm"], signal["mint"], signal.get("position_id")
        if not uid or arm not in self.arms or mint == SOL_MINT:
            return
        with connection(self.path) as db:
            cfg, row = control(db)
            a = account(db, arm)
            if queued < row["changed"] or cfg["mode"] != "shadow" or blocked(a, cfg, self.now()):
                return
            if db.execute("SELECT 1 FROM trades WHERE id=?", (uid,)).fetchone():
                return
        if self.now() - queued > 30:
            return self.skip(arm, "Przeterminowany sygnał")
        amount = cfg["amount"]
        try:
            wait = queued + cfg["delay_ms"]/1000 - self.now()
            if wait > 0:
                self.sleep(wait)
            q = get_quote(self.quote, SOL_MINT, mint, amount, entry=True, fresh=True)
            raw = int(q["out_amount_raw"])
            qty = raw * (10000 - cfg["slip_bps"]) // 10000
            if qty <= 0:
                return self.skip(arm, "Za mała ilość po poślizgu")
            buy = side(q, cfg, self.sampler, opening=True)
            back = get_quote(self.quote, mint, SOL_MINT, qty, fresh=True)
            mark, costs = exit_costs(dict(cfg=cfg, buy=buy, qty=qty, quoted_qty=raw), back, self.sampler)
        except Exception:
            return self.skip(arm, "Brak wyceny lub danych o kosztach")
        cost = amount + buy["total"]
        debit = cost + buy["rent"]
        required = amount + buy["rent"] + costs["total"] - costs["slip"] + cfg["reserve"]
        if a["cash"] < required:
            return self.skip(arm, "Brak SOL na depozyt, opłaty i rezerwę")
        expected = max(cost - mark, costs["total"])
        if expected * 10000 > amount * cfg["max_cost_bps"] or cost - mark >= cfg["position_loss"]:
            return self.skip(arm, f"Koszt cyklu {expected/amount:.2%} przekracza limit")
        now = self.now()
        if now - queued > 30:
            return self.skip(arm, "Wycena po terminie")
        pred = signal.get("shadow_prediction")
        p = dict(id=uid, mint=mint, name=str(signal["name"])[:64], opened=now, cost=cost,
                 quoted_qty=raw, buy=buy, costs=costs, expected=expected, entry_ms=round((now-queued)*1000),
                 qty=qty, mark=mark, peak=cost, checked=now, failed=0, cfg=cfg,
                 rules={k:self.arms[arm][k] for k in ("tp","sl","trail","max_min")},
                 prediction=pred if isinstance(pred, (int,float)) and math.isfinite(pred) else None)
        with connection(self.path, True) as db:
            # Stop and limit changes during network I/O must cancel pending entries.
            current = account(db, arm)
            if (control(db)[1]["revision"] != row["revision"] or blocked(current, cfg, now)
                    or current["cash"] < required):
                return
            if db.execute("SELECT 1 FROM trades WHERE id=?", (uid,)).fetchone():
                return
            db.execute("UPDATE accounts SET cash=cash-?,position=?,note='' WHERE arm=?",
                       (debit, json.dumps(p), arm))
        self.notify("shadow_trade", "open:"+uid, "SHADOW · kupno · "+arm,
                    f"{p['name']} · {amount/SOL:.6f} wirtualnego SOL")

    def _value(self, p, fresh=False):
        q = get_quote(self.quote, p["mint"], SOL_MINT, p["qty"], fresh=fresh)
        return exit_costs(p, q, self.sampler)

    def _missing(self, arm, p):
        p["failed"] += 1
        with connection(self.path, True) as db:
            db.execute("UPDATE accounts SET position=?,note=? WHERE arm=? AND position IS NOT NULL",
                       (json.dumps(p), "Brak wyceny sprzedaży", arm))
        if p["failed"] == 3:
            self.notify("shadow_problem", "quote:"+p["id"], "SHADOW · brak wyjścia", arm)

    def monitor(self, arm, p):
        cfg, rules = p["cfg"], p["rules"]
        try:
            mark, costs = self._value(p, fresh=bool(p.get("pending")))
        except Exception:
            return self._missing(arm, p)
        now = self.now()
        p.update(mark=mark, peak=max(p["peak"], mark), checked=now, failed=0, costs=costs)
        cost, peak = p["cost"], p["peak"]
        pnl = mark - cost
        reason = None
        if pnl <= -cfg["position_loss"] or mark <= cost * (1-rules["sl"]):
            reason = "SL"
        elif mark >= cost * (1+rules["tp"]):
            reason = "TP"
        elif peak > cost and mark <= peak * (1-rules["trail"]):
            reason = "Trailing"
        elif now - p["opened"] >= rules["max_min"] * 60:
            reason = "Czas"
        if p.get("pending"):
            reason = p["pending"]
        elif reason and cfg.get("delay_ms"):
            p.update(pending=reason, triggered=now)
            with connection(self.path, True) as db:
                db.execute("UPDATE accounts SET position=? WHERE arm=?", (json.dumps(p),arm))
            self.sleep(cfg["delay_ms"]/1000)
            try:
                mark, costs = self._value(p, fresh=True)
            except Exception:
                return self._missing(arm, p)
            now = self.now()
            pnl = mark - cost
            p.update(mark=mark, checked=now, costs=costs)
        if reason:
            p["exit_ms"] = round((now - p.get("triggered", now))*1000)
        with connection(self.path, True) as db:
            a = account(db, arm)
            if not a["position"] or json.loads(a["position"])["id"] != p["id"]:
                return
            if not reason:
                db.execute("UPDATE accounts SET position=?,note='' WHERE arm=?", (json.dumps(p),arm))
                return
            cash = a["cash"] + mark + p.get("buy", {}).get("rent", 0)
            day = today(now)
            daily = (a["daily"] if a["day"] == day else 0) + max(0, -pnl)
            db.execute("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (p["id"],arm,p["name"],p["mint"],p["opened"],now,cost,mark,cash,
                        reason,p["prediction"],json.dumps(p)))
            db.execute("""UPDATE accounts SET cash=?,high=max(high,?),day=?,daily=?,
                          position=NULL,note='' WHERE arm=?""", (cash,cash,day,daily,arm))
            limit = blocked(account(db, arm), control(db)[0], now)
        self.notify("shadow_trade", "close:"+p["id"], "SHADOW · sprzedaż · "+arm,
                    f"{reason} · {p['name']} · {pnl/SOL:+.7f} SOL")
        if limit:
            self.notify("shadow_problem", "limit:"+p["id"], "SHADOW · wstrzymanie", arm+" · "+limit)

    def tick(self):
        now = self.now()
        with connection(self.path, True) as db:
            cfg, row = control(db)
            delta = now - max(row["heartbeat"], row["changed"])
            elapsed = delta if cfg["mode"] == "shadow" and 0 < delta <= 60 else 0
            db.execute("UPDATE control SET heartbeat=?,seconds=seconds+?", (now,elapsed))
            positions = db.execute("SELECT arm,position FROM accounts WHERE position IS NOT NULL").fetchall()
        for a in positions:
            self.monitor(a["arm"], json.loads(a["position"]))

    def run(self):
        next_tick = 0
        while True:
            try:
                if self.now() >= next_tick:
                    self.tick()
                    next_tick = self.now() + 10
                try:
                    event = self.inbox.get(timeout=1)
                except queue.Empty:
                    continue
                self.enter(*event)
            except Exception:
                LOG.exception("SHADOW: błąd symulacji")
                time.sleep(3)


def start(path, arms, adapter, notify):
    wallet = Wallet(path, arms, adapter.quote, notify, sampler=FeeSampler())
    threading.Thread(target=wallet.run, name="shadow-wallet", daemon=True).start()
    return wallet


def report(path, now=None):
    """Read one consistent snapshot; the panel never creates a missing database."""
    now = time.time() if now is None else now
    with connection(path) as db:
        cfg, row = control(db)
        active = 0 <= now - row["heartbeat"] < 65 and row["heartbeat"] > 0
        wallets = []
        for a in db.execute("SELECT * FROM accounts ORDER BY arm"):
            arm = a["arm"]
            pos = json.loads(a["position"]) if a["position"] else None
            stats = db.execute("""SELECT count(*) AS n,
                coalesce(sum(proceeds>cost),0) AS wins,
                count(json_extract(details,'$.costs.total')) AS modeled,
                sum(json_extract(details,'$.costs.total')) AS expenses,
                sum(json_extract(details,'$.costs.gross')) AS gross,
                coalesce(sum(proceeds-cost),0) AS net, count(prediction) AS predicted,
                avg((prediction>0)=(proceeds>cost)) AS accuracy,
                avg(abs(prediction-100.0*(proceeds-cost)/cost)) AS mae
                FROM trades WHERE arm=?""", (arm,)).fetchone()
            series = [r[0] for r in db.execute(
                "SELECT balance FROM trades WHERE arm=? ORDER BY closed DESC LIMIT 200", (arm,))]
            curve = list(reversed(series))
            if stats["n"] <= 200:
                curve.insert(0, START)
            equity = a["cash"] + (pos["mark"] + pos.get("buy", {}).get("rent", 0) if pos else 0)
            if pos:
                curve.append(equity)
            checks = dict(week=row["seconds"] >= 7*86400, sample=stats["n"] >= 100,
                          profit=stats["net"] > 0, settled=pos is None,
                          running=active and cfg["mode"] == "shadow",
                          limits=not blocked(a,cfg,now))
            wallets.append(dict(arm=arm, cash=a["cash"], equity=equity, curve=curve,
                                position=pos, block=blocked(a,cfg,now), checks=checks,
                                skipped=a["skipped"], note=a["note"], **dict(stats)))
        history = []
        for trade in db.execute("""SELECT arm,name,mint,opened,closed,cost,proceeds,balance,
                                  reason,prediction,details FROM trades ORDER BY closed DESC LIMIT 100"""):
            item = dict(trade)
            details = json.loads(item.pop("details"))
            item.update({k:details.get(k) for k in ("costs","entry_ms","exit_ms")})
            history.append(item)
    return dict(wallets=wallets, config=cfg, revision=row["revision"], active=active,
                seconds=row["seconds"], heartbeat=row["heartbeat"], history=history)
