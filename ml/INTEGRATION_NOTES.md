# ML integration boundaries

- `dex_bot.py` calls the stdlib-only feature mapper and SQLite store at paper
  position creation and finalized paper close. ML errors are logged and do not
  veto or alter trades.
- The decision ID is persisted on the position JSON; legacy open positions with
  no ID continue to close normally and are not backfilled.
- The mapper reads only fields on the decision-time normalized pool. Unknown
  measurements remain null. Provider and flow-window labels prevent GMGN 24h
  counts from being mistaken for GeckoTerminal 5m counts.
- `ml/ml_base/train.py` reads only labeled rows from the current schema version,
  groups validation by mint, and writes candidate artifacts only. No module in
  this package is imported into risk sizing, position management, or signing.
- `ml/ml_base/shadow.py` records optional candidate-only predictions and queues
  gated research training after paper labels. Candidates remain un-deployed;
  failures are logged and must not affect trading.
- `dex_trades.csv` remains reporting history only; it is not a training source.
- Paper decision autopsies are stored separately from the ML feature schema.
  They retain the entry risk/size and pool-local condition, then attach exit
  reason, hold time, modeled slippage, and net result after the paper label.
- `pool_condition` is token-local momentum context, not a broad market regime;
  no market-wide benchmark is currently available to classify honestly.
- Stage 1-6 additions (rejection analytics, false-rejection observer, market
  regime, strategy performance by regime, adaptive strategy engine, extended ML
  evaluation) are research/observation only. None may bypass Risk Engine,
  change sizing, authorize transactions, or switch PAPER to LIVE.
- `dex_bot.record_rejection` is optional and best-effort: analytics failures are
  logged and never change a safety decision or trade outcome.
- Migrations are additive and idempotent (`connect()` creates missing tables and
  columns). Existing decisions and audits are never overwritten or backfilled
  with guessed regimes.
- `LIVE_MODE` remains `off` by default; `LIVE_CONFIRM` is not set by any stage.
