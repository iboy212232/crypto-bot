"""Chronological research on completed minute bars. Never executes orders."""
import json
import time

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss
from sklearn.preprocessing import StandardScaler

FEATURES = ["return_1m", "return_4m", "buy_share", "volume_change", "trades", "wallets"]
HORIZON = 5


def minute_bars(db, mint, quote):
    trades = pd.read_sql_query("""SELECT ts,wallet,side,cost,price FROM trades
        WHERE mint=? AND quote=? ORDER BY ts""", db, params=(mint, quote))
    if trades.empty:
        return pd.DataFrame()
    # Only complete minutes. Without a trade there is no reliable execution price.
    trades["minute"] = trades.ts // 60
    trades["buy"] = trades.cost.where(trades.side == "buy", 0)
    trades["buyer"] = trades.wallet.where(trades.side == "buy")
    trades["seller"] = trades.wallet.where(trades.side == "sell")
    bars = trades.groupby("minute").agg(price=("price", "median"), volume=("cost", "sum"),
                                        buy=("buy", "sum"), trades=("price", "size"),
                                        wallets=("wallet", "nunique"), buyers=("buyer", "nunique"),
                                        sellers=("seller", "nunique"))
    covered = db.execute("SELECT max(stop) FROM coverage WHERE mint=?", (mint,)).fetchone()[0]
    if not covered:
        return pd.DataFrame()
    bars = bars.loc[bars.index < covered // 60].copy()
    bars["ts"] = (bars.index + 1) * 60
    bars["mint"], bars["quote"] = mint, quote
    bars["sell"] = bars.volume - bars.buy
    return bars


def examples(bars):
    if bars.empty:
        return bars
    bars = bars.copy()
    bars["return_1m"] = bars.price / bars.price.shift() - 1
    bars["return_4m"] = bars.price / bars.price.shift(4) - 1
    bars["buy_share"] = bars.buy / bars.volume
    bars["volume_change"] = np.log(bars.volume / bars.volume.shift().rolling(4).mean())
    bars["target_return"] = (bars.price.shift(-HORIZON) / bars.price - 1).where(
        bars.ts.shift(-HORIZON) == bars.ts + HORIZON * 60)
    complete = bars.ts - bars.ts.shift(4) == 240
    return bars.loc[complete].replace([np.inf, -np.inf], np.nan).dropna(subset=FEATURES)


def fit(frame):
    valid = frame.dropna(subset=["target_return"]).sort_values("ts")
    report = {"samples": len(valid), "horizon_minutes": HORIZON, "features": FEATURES}
    if len(valid) < 100:
        return dict(report, status="waiting_for_100_samples")
    split = int(valid.ts.iloc[int(len(valid) * 0.8)])
    train = valid[valid.ts + HORIZON * 60 < split]
    test = valid[valid.ts >= split]
    y = (train.target_return > 0).astype(int)
    if len(train) < 60 or len(test) < 20 or y.nunique() != 2:
        return dict(report, status="insufficient_time_or_classes")
    scaler = StandardScaler().fit(train[FEATURES])
    model = LogisticRegression(max_iter=500).fit(scaler.transform(train[FEATURES]), y)
    predicted = model.predict_proba(scaler.transform(test[FEATURES]))[:, 1]
    actual = (test.target_return > 0).astype(int)
    latest = frame.sort_values("ts").groupby(["mint", "quote"]).tail(1).copy()
    latest["prob_up"] = model.predict_proba(scaler.transform(latest[FEATURES]))[:, 1]
    return dict(report, status="trained", train=len(train), test=len(test), split_ts=split,
                brier=float(brier_score_loss(actual, predicted)),
                baseline_brier=float(brier_score_loss(actual, np.full(len(test), y.mean()))),
                mean=scaler.mean_.tolist(), scale=scaler.scale_.tolist(),
                weights=model.coef_[0].tolist(), intercept=float(model.intercept_[0]),
                latest=latest[["mint", "quote", "ts", "price", "prob_up"]].to_dict("records"))


def learn(db, directory):
    groups = db.execute("SELECT DISTINCT mint,quote FROM trades").fetchall()
    frames = []
    timeline = directory / "minutes.tmp"
    with timeline.open("w", encoding="utf-8", newline="") as output:
        columns = ["end_utc","mint","quote","price","trades","wallets","buyers","sellers","buy","sell","volume"]
        output.write(",".join(columns) + "\n")
        for pair in groups:
            bars = minute_bars(db, *pair)
            if bars.empty:
                continue
            bars["end_utc"] = pd.to_datetime(bars.ts, unit="s", utc=True)
            bars[columns].to_csv(output, index=False, header=False)
            frames.append(examples(bars))
    timeline.replace(directory / "minutes.csv")
    frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    result = fit(frame) if not frame.empty else {"status": "waiting_for_bars", "samples": 0}
    result.update(updated=int(time.time()), markets=len(groups))
    tmp = directory / "report.tmp"
    tmp.write_text(json.dumps(result, indent=2, allow_nan=False))
    tmp.replace(directory / "report.json")
    return {k: v for k, v in result.items() if k not in ("features","mean","scale","weights","latest")}
