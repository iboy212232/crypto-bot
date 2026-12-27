# ML and on-chain analytics (Stages 9–14)

This document describes the **optional** analytics layer in `ml/ml_base/`.
It is meant for people who want to read the data, experiment with ML
or develop the project. **You do not need to know any of this to run the bot in
paper mode.**

## The most important rule

The analytics modules are separated from the trading path:

- they do not sign or send transactions,
- they do not change risk limits,
- they do not enable LIVE mode,
- a data provider failure ends in missing/unknown information, not in a
  seemingly safe value.

In other words: analytics **observes and describes**, but does not authorise trades.

## Stage 9 — On-chain intelligence (`ml/ml_base/onchain.py`)

- Unifies token and pool data from the GeckoTerminal, GMGN and RPC adapters:
  market cap, FDV, holders, concentration, KOL/smart money activity,
  bundle/rug, liquidity, volume and fees.
- The adapters are testable offline; a shared client provides timeout, retry,
  cache, rate limiting and a circuit breaker.
- `OnchainIntel` normalises provider responses; missing data stays
  `None`, and the result carries a confidence level and a list of sources.
- Snapshots are appended to the `onchain_snapshots` table in SQLite; reading a
  single snapshot and a summary are available.
- A missing fee value is not treated as a 0 bps fee. Zero means
  only a value explicitly returned by the provider.

## Stage 10 — Wallet tracking (`ml/ml_base/wallet.py`)

- The GMGN and Solana RPC adapters fetch public wallet data: balance,
  holdings, PnL, transactions and labels, as far as the provider exposes them.
- The layer has timeout, retry, cache, rate limiting and a circuit breaker; it does not
  need a private key to read a public address.
- Snapshots go additively into the `wallet_snapshots` table. Unknown fields
  stay unknown; source errors are not interpreted as a zero balance.
- Importing an address into the watchlist does not fetch data by itself.
  Fetching requires a separate call of the adapter/tracker.

## Stage 11 — Copy-trading signals (`ml/ml_base/copy_trading.py`)

- `CopyWatchlist` stores public addresses, labels (KOL, smart money,
  whale), status and notes in the `copy_watchlist` table.
- `detect_copy_signals(current, previous)` compares snapshots and can detect
  new holdings (buy), disappearing holdings (sell) or a rise in the number of
  transactions (activity/transfer).
- Signals are observational and may be stored in the `copy_signals` table;
  `CopyTrader` stays disabled by default (`DEFAULT_COPY_ENABLED = False`).
- There is no automatic trade copying, signing or order sending here. Signal data
  is not consent to trade.

**Operational run (Stage 11 — advisory/paper):**

- The bot checks the watched wallets automatically every `COPY_TICK_SEC` seconds
  (60 s by default).
- For every address in `copy_watchlist` (`enabled_only`) it fetches the current
  snapshot from the chain, compares it with the previous one and writes signals to the
  `copy_signals` table.
- `COPY_CONFIDENCE_MIN` (low/medium/high) sets the accuracy threshold for
  auto-copy.
- `COPY_AUTO_COPY=YES` turns on paper auto-copying (writes `copied=1`);
  disabled by default.
- Configuration: `COPY_TICK_SEC`, `COPY_CONFIDENCE_MIN`, `COPY_AUTO_COPY`
  in `.env`.
- The web dashboard shows a signal summary under `/api/state` →
  `copy_trading`.

## Stage 12 — KOL Tracking (`ml/ml_base/kol.py`)

- `detect_kol_signals(current, previous, watchlist)` uses the Stage 11 snapshot
  comparison and keeps signals from wallets labelled KOL or smart
  money.
- `kol_consensus(signals)` aggregates signals per mint, counts unique buying/selling
  wallets, the number and value of signals, the net direction, the consensus
  level and a strength of 0–1. Transfers do not affect the direction.
- The default consensus window is 1 hour; the medium/high levels require
  at least 2/3 different wallets respectively.
- `KOLTracker` offers watch/unwatch, a snapshot check, consensus,
  top tokens and a summary. Signals are appended to `kol_signals`.
- The result is advisory only: `can_place_trade` is always `False`.

## Stage 13 — Fee Analysis (`ml/ml_base/fees.py`)

- `analyze_fees()` computes the estimated round-trip cost in bps: buy fee +
  sell fee + two transfer fees (if known) + estimated slippage.
  It also exposes the percentage cost, confidence and warning flags.
- Cost levels: low, medium, high, extreme or unknown. Missing all
  fee data leaves the cost as `None` and the risk as `unknown`; it does not
  assume zero.
- `is_fee_acceptable()` is only a helper/advisory gate. An unknown
  cost is unacceptable (fail-closed); the function does not authorise trades.
- Analyses can be stored additively in the `fee_analyses` table;
  `FeeAnalyzer` offers fetch, read and summary.

## Stage 14 — Token risk and market-cap depth (`ml/ml_base/token_risk.py`)

- `analyze_token_risk()` computes a transparent 0–100 score and risk flags
  from FDV relative to market cap, liquidity, the market cap/liquidity ratio,
  concentration and number of holders, bundle rate, rug ratio and volume.
- The result contains the source values, computed indicators, data availability,
  confidence, the score, a low/medium/high/extreme/unknown level and explanatory
  flags.
- No measurements give `risk=unknown`, `risk_score=None`; negative and invalid
  measurements cannot be presented as safe values.
- `is_risk_acceptable()` rejects an unknown result. It is advisory only and does not
  change the bot limits or approve orders.
- Analyses can be stored additively in the `token_risk_scores` table;
  `TokenRiskAnalyzer` offers fetch, read and summary.

## Other analytics modules

| Module | What it does |
|---|---|
| `ml_base/autopsy.py` | post-mortem: why an entry looked good/bad |
| `ml_base/features.py` | turns pool data into numeric features |
| `ml_base/market_regime.py` | market regime classification (bull/bear/sideways etc.) |
| `ml_base/rejection_observer.py` | passive observation of rejected tokens after 5/15/30/60 min |
| `ml_base/shadow.py` | records predictions on the side, with no effect on trading |
| `ml_base/store.py` | SQLite: decisions, audits, rejections, results |
| `ml_base/train.py` | chronological model training (offline) |
| `ml_base/evaluation.py` | metrics, calibration, drift |
| `ml_base/adaptive_strategy.py` | ranking of arms for PAPER mode |
| `ml_base/strategy_performance.py` | strategy results split by market regime |

## How to run the ML tests

```bash
pip install -r ml/requirements-ml.txt
PYTHONPATH=. python -m unittest discover -s ml/tests
```

On Windows PowerShell:

```powershell
$env:PYTHONPATH="."
python -m unittest discover -s ml/tests
```

Tests that need `scikit-learn` are skipped when this optional dependency
is not installed.

## Where to look for details

- `ml/README.md` — instructions for the ML package,
- `ml/INTEGRATION_NOTES.md` — integration notes,
- `docs/reports/` — reports of stages 1–3 and the audit,
- `docs/wiki/code.md` — a map of the whole project.
