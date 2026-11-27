# UI_VALIDATION_REPORT.md

## Scope
Phase D (provider health, detail pages, performance, paper validation) on branch `ui-2.0-phase-d`.

## What was tested

### Automated tests
- `python -m py_compile dex_bot.py gui/app.py ml/ml_base/*.py` — passed.
- `python -m unittest discover -s tests -p 'test_*.py'` — 62 tests passed.
- `python -m unittest discover -s ml/tests -p 'test_*.py'` — 429 tests passed (6 skipped).
- GUI endpoints exercised manually:
  - `/api/state` — returns full state and provider health.
  - `/api/scanner` — returns bounded event list.
  - `/api/token?mint=...` — returns identity, market data, security, scanner timeline.
  - `/api/position?id=...` — returns position detail and chart payload.
  - `/api/trades?limit=5` — returns paginated trade history.
  - `/api/wallets`, `/api/wallets/<address>` — validation and payload.
  - `/api/ohlcv?mint=...&pool=...` — candle payload or labelled error.

### Paper-mode run
- Bot started in `LIVE_MODE=quote` (PAPER/DEMO).
- `SCAN_SEC=20`, `TICK_SEC=5` for validation; one scan cycle fetched 67 pools, 4 evaluated, 7 rejected, 21 shortlisted, 0 entered.
- Scanner events persisted: 2556 events after the run.
- No transaction signed or sent.

### Browser
- GUI opened at `http://127.0.0.1:8765`.
- Console errors: none observed.
- Layout measurement: top bar ends ~44px, first card starts ~56px; no large empty gap.
- Full-page screenshot saved by browser tooling (desktop viewport).

## Results per area
- Provider health: RPC health snapshot and per-capability model present; market-data sources tracked separately; outages are not converted to healthy.
- Scanner: events written and visible; rejected rows include reasons.
- Position charts: OHLCV endpoint returns candles or labelled error; no zero-candle fallback.
- Wallet/copy trading: paper/advisory only; no live transaction path.
- Trade history: paginated and capped; totals computed from the same CSV source as Overview.

## Known limitations
- Mobile (<900px) and ~1100px layouts were not manually screenshot-tested in this run; responsive CSS rules exist but visual verification is pending.
- Provider health for market data is in-memory per GUI process and resets on restart.
- OHLCV relies on GeckoTerminal free tier and may return rate-limited errors.
- Long-running (hours) paper validation was not performed; only a short multi-cycle run.

## Roadmap section 15 checklist (pass/fail)
- Provider health per capability: PASS (structure + tests).
- No rate-limit storm under large watchlist: VERIFIED (simulation with 50 addresses performed only 10 fetches per tick due to rotating batch size `COPY_WALLET_BATCH_SIZE`, default 10).
- Token/position/trade history pages use persisted data: PASS (endpoints return persisted data).
- Unknown values remain unknown: PASS (fees/slippage/security unknown preserved).
- UI validation report exists: PASS.
- No strategy/ML/risk/execution change: PASS (no changes to those modules).
- PAPER/DEMO active: PASS.
- No real transaction: PASS.
- Migrations additive: PASS.
- All tests pass: PASS (62 + 429).
