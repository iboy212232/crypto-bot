"""Eksport i import danych bota w jednym pliku zip. Bez .env, kluczy, adresu RPC i ustawień.

Importowany plik jest niezaufany: tylko znane nazwy, limit rozmiaru, sumy z manifestu,
żadnego pickle. Import wyłącznie dodaje.
"""
import csv
import hashlib
import io
import json
import math
import re
import sqlite3
from contextlib import closing
import time
import zipfile

import memory
import paper_trades
import token_intel
from ml.ml_base import adaptive_strategy, market_regime, strategy_learner as learner
from ml.ml_base.ledger_schema import initialize_ledger
from ml.ml_base.trade_repository import LedgerError, SqliteTradeRepository, default_ledger_path

FORMAT, VERSION = "cryptobot-export", 1
CATEGORIES = {
    "trades": ("trades.csv",), "pnl": ("pnl.csv",), "memory": ("memory.jsonl",),
    "intel": ("intel.jsonl",), "strategy": ("strategy.json",), "model": ("ml/learner.json", "ml/report.json"),
}
ALLOWED = {name for names in CATEGORIES.values() for name in names}
MAX_BYTES = 50 * 1024 * 1024
MAX_CELLS = 5000
_CELL = re.compile(r"[\w.+-]{1,40}(\|(liq|age|m5):[\w.+<>=-]{1,20}){3}", re.ASCII)


# --- tabele -------------------------------------------------------------------

def _columns(con, table):
    return [row[1] for row in con.execute(f"PRAGMA table_info({table})")]


def _intel_db():
    con = token_intel.connect(token_intel.DEFAULT_DB)
    token_intel._ensure(con)
    return con


def _strategy_db():
    con = market_regime.connect(market_regime.DEFAULT_DB)
    market_regime._ensure_table(con)
    adaptive_strategy._ensure_table(con)
    return con


def _memory_db():
    return memory._connect()


TABLES = {"memory_events": _memory_db, "token_intel": _intel_db,
          "market_regime_snapshots": _strategy_db, "adaptive_recommendations": _strategy_db}
KEY = {"memory_events": "event_id", "token_intel": "decision_id",
       "market_regime_snapshots": "snapshot_id", "adaptive_recommendations": "recommendation_id"}


def _rows(table):
    con = TABLES[table]()
    try:
        names = _columns(con, table)
        return [dict(zip(names, tuple(r))) for r in con.execute(f"SELECT {','.join(names)} FROM {table}")]
    finally:
        con.close()


def _new_rows(table, rows):
    """Wiersze, których klucza jeszcze nie ma."""
    con = TABLES[table]()
    try:
        have = {r[0] for r in con.execute(f"SELECT {KEY[table]} FROM {table}")}
    finally:
        con.close()
    out = {}
    for row in rows:
        key = row.get(KEY[table])
        if not isinstance(key, str) or not key:
            raise ValueError(f"brak identyfikatora w {table}")
        if key not in have:
            out.setdefault(key, row)
    return list(out.values())


def _insert(con, table, rows):
    """Tabele i kolumny pochodzą z lokalnego schematu. Pomijamy tylko duplikaty."""
    columns = _columns(con, table)
    done = []
    for row in rows:
        key = row.get(KEY[table])
        if not isinstance(key, str) or not key:
            raise ValueError(f"brak identyfikatora w {table}")
        if con.execute(f"SELECT 1 FROM {table} WHERE {KEY[table]}=?", (key,)).fetchone():
            continue
        cols = [c for c in columns if c in row]
        con.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    tuple(row[c] for c in cols))
        done.append(row)
    return done


# --- eksport --------------------------------------------------------------------

def _history():
    path = default_ledger_path()
    if not path.is_file():
        return []
    with SqliteTradeRepository(path, read_only=True) as repo:
        return repo.history_rows("PAPER")


def _csv(fields, rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def _jsonl(rows):
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def _build(category):
    """[(nazwa pliku, treść, liczba wierszy)]"""
    if category == "trades":
        rows = _history()
        return [("trades.csv", _csv(paper_trades.PAPER_TRADE_FIELDS, rows), len(rows))]
    if category == "pnl":
        days = {}
        for t in _history():
            day = days.setdefault(time.strftime("%Y-%m-%d", time.localtime(t["ts"])), [0, 0.0])
            day[0] += 1
            day[1] += t["pnl_usd"] or 0
        rows = [{"day": d, "n": n, "pnl_usd": round(usd, 6)} for d, (n, usd) in sorted(days.items())]
        return [("pnl.csv", _csv(("day", "n", "pnl_usd"), rows), len(rows))]
    if category == "memory":
        rows = _rows("memory_events")
        return [("memory.jsonl", _jsonl(rows), len(rows))]
    if category == "intel":
        rows = _rows("token_intel")
        return [("intel.jsonl", _jsonl(rows), len(rows))]
    if category == "strategy":
        regimes, recs = _rows("market_regime_snapshots"), _rows("adaptive_recommendations")
        return [("strategy.json", json.dumps({"regimes": regimes, "recommendations": recs}), len(regimes) + len(recs))]
    prop = learner.active_proposal(learner.DEFAULT_DB)
    if not prop:
        return []
    gate, mults = json.loads(prop["gate_json"]), json.loads(prop["mults_json"])
    model = {"kind": "learner-mults", "version": 1, "cells": list(learner.CAT_FEATURES),
             "n_train": prop["n_train"], "gate": gate, "mults": mults}
    report = {"ts": prop["ts"], "n_train": prop["n_train"], "gate": gate}
    return [("ml/learner.json", json.dumps(model), len(mults)), ("ml/report.json", json.dumps(report), 1)]


def export(dest, categories, source="android"):
    """Zapisuje zip i zwraca manifest."""
    files = [f for c in categories if c in CATEGORIES for f in _build(c)]
    manifest = {"format": FORMAT, "version": VERSION, "date": time.time(), "source": source,
                "files": {name: {"rows": n, "sha256": hashlib.sha256(text.encode()).hexdigest()}
                          for name, text, n in files}}
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest))
        for name, text, _ in files:
            z.writestr(name, text.encode())
    return manifest


# --- import -------------------------------------------------------------------

def _model(text):
    """Mnożniki z pliku albo ValueError; cokolwiek poza formatem odrzuca całość."""
    data = json.loads(text)
    mults = data.get("mults") if isinstance(data, dict) else None
    if (not isinstance(mults, dict) or data.get("kind") != "learner-mults" or data.get("version") != 1
            or data.get("cells") != list(learner.CAT_FEATURES) or len(mults) > MAX_CELLS):
        raise ValueError("zły format modelu")
    for cell, mult in mults.items():
        if (not _CELL.fullmatch(cell) or isinstance(mult, bool) or not isinstance(mult, (int, float))
                or not learner.MULT_MIN <= mult <= learner.MULT_MAX):
            raise ValueError("model ma mnożnik spoza 0,25-1,25 albo złą komórkę")
    gate = data.get("gate") if isinstance(data.get("gate"), dict) else {}
    clean = {k: gate[k] for k in ("delta_usd", "delta_p05", "positive_folds", "passed")
             if isinstance(gate.get(k), (int, float))}
    n_train = data.get("n_train")
    if isinstance(n_train, int) and not 0 <= n_train < 2**63:
        raise ValueError("nieprawidłowa liczba przykładów")
    return {"mults": mults, "gate": dict(clean, imported=True),
            "n_train": n_train if isinstance(n_train, int) else 0}


def _dicts(rows):
    rows = list(rows)
    for row in rows:
        if not isinstance(row, dict) or any(isinstance(v, (dict, list)) for v in row.values()):
            raise ValueError("zły wiersz danych")
        for value in row.values():
            if isinstance(value, int) and not -(2**63) <= value < 2**63:
                raise ValueError("liczba poza zakresem SQLite")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("nieprawidłowa liczba")
    return rows


def _read(path):
    """Sprawdza plik i zwraca (manifest, {nazwa: tekst})."""
    try:
        with zipfile.ZipFile(path) as z:
            infos = {i.filename: i for i in z.infolist()}
            if len(infos) != len(z.infolist()) or set(infos) - ALLOWED - {"manifest.json"}:
                raise ValueError("w pliku są nieznane pozycje")
            if sum(i.file_size for i in infos.values()) > MAX_BYTES:
                raise ValueError("plik po rozpakowaniu jest za duży")
            manifest = json.loads(z.read("manifest.json"))
            if manifest.get("format") != FORMAT or manifest.get("version") != VERSION:
                raise ValueError("to nie jest eksport CryptoBota w wersji 1")
            files = {}
            for name in set(infos) - {"manifest.json"}:
                raw = z.read(name)
                if hashlib.sha256(raw).hexdigest() != manifest["files"][name]["sha256"]:
                    raise ValueError(f"suma się nie zgadza: {name}")
                files[name] = raw.decode("utf-8")
            if set(files) != set(manifest["files"]):
                raise ValueError("brakuje plików z manifestu")
    except (zipfile.BadZipFile, KeyError, TypeError, AttributeError, UnicodeError) as e:
        raise ValueError(f"uszkodzony plik ({type(e).__name__})") from e
    return manifest, files


def _parse(files):
    """{kategoria: dane}; wszystko sprawdzone przed pierwszym zapisem."""
    out = {}
    try:
        if "trades.csv" in files:
            out["trades"] = list(csv.DictReader(io.StringIO(files["trades.csv"])))
            for row in out["trades"]:
                if (None in row or not all(row.get(k) for k in ("trade_id", "arm", "mint", "reason"))
                        or not 0 < float(row["ts"]) < 253402300800):
                    raise ValueError("nieprawidłowa transakcja")
        if "memory.jsonl" in files:
            out["memory"] = _dicts(json.loads(l) for l in files["memory.jsonl"].splitlines() if l)
            for row in out["memory"]:     # te wiersze wpływają na wejścia bota
                key, ts, pnl = str(row.get("bucket_key")), float(row["ts"]), float(row["pnl_pct"])
                if (not _CELL.fullmatch(key) or row.get("arm") != key.split("|")[0]
                        or not (0 < ts < 253402300800 and math.isfinite(pnl))):
                    raise ValueError("zły wiersz pamięci")
        if "intel.jsonl" in files:
            out["intel"] = _dicts(json.loads(l) for l in files["intel.jsonl"].splitlines() if l)
        if "strategy.json" in files:
            data = json.loads(files["strategy.json"])
            out["strategy"] = (_dicts(data["regimes"]), _dicts(data["recommendations"]))
        if "ml/learner.json" in files:
            out["model"] = _model(files["ml/learner.json"])
    except (KeyError, TypeError, AttributeError, csv.Error, OverflowError) as e:
        raise ValueError(f"uszkodzone dane ({type(e).__name__})") from e
    return out


def _known_trades():
    path = default_ledger_path()
    if not path.is_file():
        return set()
    with SqliteTradeRepository(path, read_only=True) as repo:
        return repo.known_trade_ids()


def _same_model(model):
    prop = learner.active_proposal(learner.DEFAULT_DB)
    return bool(prop) and json.loads(prop["mults_json"]) == model["mults"]


def preview(path):
    """Co jest w pliku i ile z tego jest nowe. Niczego nie zapisuje."""
    manifest, files = _read(path)
    data = _parse(files)
    out = {}
    if "trades" in data:
        have = _known_trades()
        out["trades"] = (len(data["trades"]), len({r.get("trade_id") for r in data["trades"]} - have - {"", None}))
    if "memory" in data:
        out["memory"] = (len(data["memory"]), len(_new_rows("memory_events", data["memory"])))
    if "intel" in data:
        out["intel"] = (len(data["intel"]), len(_new_rows("token_intel", data["intel"])))
    if "strategy" in data:
        regimes, recs = data["strategy"]
        out["strategy"] = (len(regimes) + len(recs), len(_new_rows("market_regime_snapshots", regimes))
                           + len(_new_rows("adaptive_recommendations", recs)))
    if "model" in data:
        n = len(data["model"]["mults"])
        out["model"] = (n, 0 if _same_model(data["model"]) else n)
    return {"date": manifest.get("date"), "source": str(manifest.get("source"))[:40],
            "categories": {k: {"total": t, "new": new} for k, (t, new) in out.items()}}


def _prepare_tables(data):
    # Tworzenie schematów może wykonać COMMIT, więc musi poprzedzać import.
    for category, connect in (("memory", _memory_db), ("intel", _intel_db), ("strategy", _strategy_db)):
        if category in data:
            connect().close()
    if "model" in data:
        learner._con(learner.DEFAULT_DB).close()


def _add_ml(con, data, added):
    events = []
    if "memory" in data:
        events = _insert(con, "memory_events", data["memory"])
        if events:
            memory.rebuild_in_transaction(con)
        added["memory"] = len(events)
    if "intel" in data:
        added["intel"] = len(_insert(con, "token_intel", data["intel"]))
    if "strategy" in data:
        regimes, recs = data["strategy"]
        added["strategy"] = (len(_insert(con, "market_regime_snapshots", regimes))
                             + len(_insert(con, "adaptive_recommendations", recs)))
    if "model" in data:
        model, added["model"] = data["model"], 0
        prop = con.execute("SELECT mults_json FROM learner_proposals WHERE status='PROPOSED' "
                           "ORDER BY id DESC LIMIT 1").fetchone()
        if not prop or json.loads(prop[0]) != model["mults"]:
            con.execute("INSERT INTO learner_proposals(ts,status,n_train,gate_json,mults_json,parent_id) "
                        "VALUES(?,'PROPOSED',?,?,?,NULL)",
                        (time.time(), model["n_train"], json.dumps(model["gate"]), json.dumps(model["mults"])))
            added["model"] = len(model["mults"])
    return events


def apply(path, categories):
    """Wspólna transakcja SQLite dla wszystkich wybranych kategorii."""
    _, files = _read(path)
    data = {k: v for k, v in _parse(files).items() if k in categories}
    trades = data.pop("trades", None)
    added, events = {}, []

    def add_attached(con):
        con.execute("ATTACH DATABASE ? AS ml_data", (str(learner.DEFAULT_DB),))
        events.extend(_add_ml(con, data, added))

    try:
        _prepare_tables(data)
        if trades is not None:
            if not default_ledger_path().is_file():
                initialize_ledger(default_ledger_path())
            with SqliteTradeRepository(default_ledger_path()) as repo:
                report = repo.import_legacy_paper(
                    trades, None, "cryptobot-export",
                    hashlib.sha256(files["trades.csv"].encode()).hexdigest(), source="transfer",
                    before_commit=add_attached if data else None)
                added["trades"] = report["imported"]
        elif data:
            with closing(sqlite3.connect(str(learner.DEFAULT_DB))) as con, con:
                con.row_factory = sqlite3.Row
                con.execute("BEGIN IMMEDIATE")
                events = _add_ml(con, data, added)
    except (sqlite3.Error, LedgerError, OverflowError) as exc:
        raise ValueError("Import nieudany. Sprawdź dane i zatrzymaj bota przed importem.") from exc

    # Log treningowy uzupełniamy dopiero po zatwierdzeniu wszystkich tabel.
    for r in events:
        memory._log_event({"ts": int(float(r["ts"])), "arm": r["arm"], "key": r["bucket_key"],
                           "pnl_pct": r["pnl_pct"], "reason": r.get("reason"), "mint": r.get("mint"),
                           "event_id": r["event_id"]})
    return added
