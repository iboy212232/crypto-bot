# Paper-trade ML research

This optional package records decision-time features and completed **paper**
trade outcomes in SQLite, then trains an offline research candidate. It has no
wallet, signing, Jupiter execution, or trade-authorization code. The bot never
loads candidate models.

## Data and limitations

- Database: `ml/data/ml_events.sqlite3` (created locally; ignored by Git).
- One snapshot per paper position/strategy, captured before outcome is known;
  the decision ID is stored with the position so it survives a restart.
- Outcomes are recorded only after the paper close computes net PnL with the
  existing fee and slippage model. Live positions are not ML-labeled.
- Features absent from a provider are stored as null. GMGN's buy counts are
  marked as 24h data; GeckoTerminal flow counts are marked as 5m data.
- `dex_trades.csv` has outcomes but no entry snapshot. It is not backfilled or
  used for training.
- Accepted trades alone are a biased sample. The minimum data gates are not
  evidence of profitability.
- `decision_audits` stores paper-entry context and finalized exit context
  separately from the versioned ML feature vector. `pool_condition` describes
  one token's observed momentum; it is not a market-wide regime classifier.

## Optional setup

Install training dependencies in the bot's environment only when you want to
train or run offline predictions; the trading process itself does not import
these libraries:

```bash
./venv/bin/pip install -r ml/requirements-ml.txt
./venv/bin/python -m ml.ml_base init-db
./venv/bin/python -m unittest discover -s ml/tests -v
```

The bot begins collecting snapshots automatically for paper positions. After
enough closed, independently observed mints have accumulated, train with:

```bash
./venv/bin/python -m ml.ml_base train
```

View labeled-data readiness, shadow metrics, and paper autopsy aggregates with
`./venv/bin/python -m ml.ml_base status`.

Training uses a chronological holdout separated by mint, requires at least 100
labels and 50 mints plus a minimum holdout, and saves a candidate only when its
holdout MAE beats a naive median baseline. Reports and candidates are written
under `ml/models/`; they are local research artifacts, never auto-promoted or
used by the bot.

## Safety boundary

Existing strategy, security checks and hard risk limits remain authoritative.
No ML output can authorize, size, or execute a trade. Do not enable live trading
based on a small paper sample or a single metric.
