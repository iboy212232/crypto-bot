"""Read-only wallet model dashboard. The web process never unpickles models."""

import json
import math
import os
import socket
import sqlite3
import time
from contextlib import closing
from functools import lru_cache
from pathlib import Path


def score(model, features):
    total = model["base"]
    for tree in model["trees"]:
        i = 0
        for _ in range(len(tree)):
            node = tree[i]
            if len(node) == 1:
                total += node[0]
                break
            column, threshold, left, right = node
            i = left if features[column] <= threshold else right
        else:
            raise ValueError("Invalid tree")
    return 1 / (1 + math.exp(-total))


@lru_cache(maxsize=1)
def _load(path, mtime):
    return json.loads(path.read_text(encoding="utf-8"))


def progress():
    path = Path(os.environ.get("MICRO_AI_CANDLES", "/app/micro/gecko.sqlite3"))
    try:
        # Keep SQLite locking active while the separate collector is writing.
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            db.execute("BEGIN")
            states = dict(db.execute("SELECT state,count(*) FROM jobs GROUP BY state"))
            bars = db.execute(
                "SELECT coalesce(sum(bars),0) FROM jobs WHERE state='data'"
            ).fetchone()[0]
            requests = [
                {"source": s, "status": k, "n": n}
                for s, k, n in db.execute(
                    "SELECT kind,status,n FROM requests ORDER BY kind,status"
                )
            ]
            limits = [
                {"source": s, "until": int(t)}
                for s, t in db.execute(
                    "SELECT provider,ready FROM limits WHERE failures>0 AND ready>?",
                    (time.time(),),
                )
            ]
        return {
            "ok": True,
            "states": states,
            "bars": bars,
            "requests": requests,
            "limits": limits,
            "updated": int(path.stat().st_mtime),
        }
    except (OSError, sqlite3.Error):
        return {"ok": False, "msg": "Brak dostępu do bazy świec. Spróbuj ponownie."}


CONTROL = Path("/app/data/micro/control.sock")


def control(action):
    if action not in ("status", "start", "stop", "auto", "gmgn", "hybrid", "gecko"):
        return {"ok": False, "msg": "Nieznana akcja"}
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(30)
            client.connect(str(CONTROL))
            client.sendall(action.encode() + b"\n")
            with client.makefile("rb") as stream:
                return json.loads(stream.readline(65536))
    except (OSError, ValueError, AttributeError):
        return {"ok": False, "msg": "Sterowanie pobieraczem niedostępne"}


def payload(query):
    if query.get("part") == ["progress"]:
        return control("status") if CONTROL.is_socket() else progress()
    root = Path(
        os.getenv(
            "MICRO_AI_DIR",
            str(Path(__file__).resolve().parents[1] / "ml/data/wallets/analysis"),
        )
    )
    path = root / "panel.json"
    if "MICRO_AI_DIR" not in os.environ and Path("/app/data/micro").is_dir():
        path = Path("/app/data/micro/panel.json")
    try:
        data = _load(path, path.stat().st_mtime_ns)
    except (OSError, ValueError):
        return {
            "ok": False,
            "msg": "Brak raportu mikro AI. Wygeneruj panel.json z analizy portfeli.",
        }
    if "wallet" in query:
        w = next(
            (x for x in data["wallets"] if x["wallet"] == query["wallet"][0]), None
        )
        if not w:
            return {"ok": False, "msg": "Nieznany portfel."}
        if query.get("part") == ["details"]:
            return {"ok": True, "rows": data["examples"].get(w["wallet"], [])}
        try:
            cost = float(query["cost"][0])
            others = int(query["others"][0])
            hour = int(query["hour"][0])
            if not (
                0 < cost <= 100000
                and 0 <= others < len(data["wallets"])
                and 0 <= hour < 24
            ):
                raise ValueError
        except (ValueError, KeyError, OverflowError):
            return {
                "ok": False,
                "msg": "Sprawdź kwotę, godzinę UTC i liczbę wcześniejszych portfeli.",
            }
        prior = w["entries"]
        rate = (w["fast"] + 1) / (prior + 2)
        return {
            "ok": True,
            "prediction": score(data["model"], [1, cost, prior, rate, others, hour]),
            "prior": prior,
            "rate": rate,
        }
    return dict(
        ok=True,
        **{k: data[k] for k in ("report", "wallets", "pairs", "bins", "start", "stop")},
    )
