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
- `dex_trades.csv` remains reporting history only; it is not a training source.
