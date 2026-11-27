# CryptoBot UI 2.0 – Phase B: Scanner events + Position charts

**For OpenCode.** Phase A (terminal shell, dense tables, working sidebar) is done on branch `ui-2.0-shell-phase-a`. Phase B makes the **Scanner** and **Open Position charts** real. Wallets / Copy Trading (baseline fix) are Phase C and are NOT part of this task.

Work on a new branch from the Phase A branch: `ui-2.0-phase-b`.

## Hard rules

1. FREE ONLY. No paid APIs or services. Optional free keys may be read from existing config but must never be required.
2. PAPER/DEMO only. Do not touch `LIVE_MODE`, signing, swaps, `.env`, or copy-trading execution.
3. Do not change strategy entry/exit rules, ML behavior, sizing, stop-loss, risk limits or execution semantics. Event capture is **observation only**: it must never change a decision, and a failure in it must never break or slow the scan loop (wrap in try/except, log once, continue).
4. No fabricated data. If something is unknown, show `Unknown`/`Unavailable`, never `0` and never `PASS`. Security `UNKNOWN` stays distinct from `PASS` and `FAIL`; provider failure fails closed exactly as today.
5. Additive SQLite migrations only, with a backup copy before any schema change. Never delete or reset existing data.
6. Keep all existing endpoints and behavior compatible. New endpoints validate method, input types, and body size. No secrets in JSON, logs or HTML.
7. No broad refactors. Small phases, run tests after each.

## Step 0 – Audit (report before editing)

Read the real code, do not trust this brief's names. Report:

- The scan pipeline in `dex_bot.py`: where pools are fetched, de-duplicated, evaluated by strategies, security-checked, rejected, shortlisted, entered. Name the exact functions and the safest hook points for observation.
- What identifies a position in the state file (`pos` key): mint? pool address? Does the bot already store price history anywhere?
- Which provider is used for market data and what rate limits are already handled.
- Baseline test results (`python -m unittest discover -s tests -p 'test_*.py'`, `ml/tests`).

## B1 – Scanner event capture + Scanner page

### Backend

Add a small, bounded event store (new SQLite table, e.g. `scan_events`, created with `CREATE TABLE IF NOT EXISTS`):

| field | notes |
|---|---|
| ts | unix seconds |
| mint, pool | exact addresses (primary identity; ticker is display only) |
| symbol | display name |
| stage | `discovered` / `evaluated` / `rejected` / `shortlisted` / `entered` |
| reason | exact rejection/skip reason code + short text, as the engine produced it |
| security | `PASS` / `FAIL` / `UNKNOWN` (as the engine determined; never upgrade UNKNOWN) |
| age_min, liq_usd, vol_5m, txns, price | only if the engine already has them, else NULL |
| arm | strategy name if applicable |

Rules: batch writes, no per-event fsync in the hot loop, retention cap (keep last ~5000 rows or 48 h, whichever is smaller), prune in the background tick. Also record one row per scan cycle in a tiny `scan_cycles` table: ts, duration, pools fetched, unique tokens, evaluated, rejected, shortlisted, entered, provider used, error if any.

### API

- `GET /api/scanner?limit=&stage=&q=&before=` returns newest-first events, paginated, with filters by stage and text (symbol/mint/pool). Cap `limit` at 200.
- Add `scanner` summary (last cycle + counters, `last_scan_age`, `stale` flag) to `/api/state` without removing any existing field.

### UI (replace the Scanner placeholder in `view-sc`)

- Dense table: token, age, liquidity, vol 5m, txns, security badge, status badge, reason (rejected rows show the exact reason), strategy.
- Badges: green PASS/SHORTLISTED, red FAIL/REJECTED, yellow UNKNOWN/BLOCKED, blue ENTERED. UNKNOWN must look different from PASS.
- Filters: stage pills (All / Rejected / Shortlisted / Entered), text filter, pagination or "load more".
- Overview: add a compact scanner-throughput card (fetched / evaluated / rejected / shortlisted / entered, last scan age, duration). Mark data older than 2 scan intervals as **stale**.
- Empty and error states: "No scanner events yet" / "Scanner data unavailable" — never an empty table that looks like zero results.
- Clicking a row selects the token (used by B2 when it has an open position).

## B2 – Open position charts

- Add the position identifiers (mint, pool if known) to the `positions` payload in `snapshot()` (read-only addition).
- Add `GET /api/ohlcv?mint=...&pool=...`: free GeckoTerminal v2 minute candles by pool address (resolve the pool from the mint only if missing). Validate base58 inputs. Public API limits are low and vary (roughly 10-30 calls/min per IP): cap total outbound calls at ~8/min, cache per pool for 45 s, fetch only for the selected position, exponential backoff on 429. Response: `{candles:[], stale:bool, error:str|null}`. On failure return an error state, never zero candles that look like a flat chart.
- UI: click a row in Open Positions to open a chart card. Plain inline SVG, no libraries. Show candles or a line, an entry-price line and marker, the last price, and stop/target levels if they exist in position state. Gaps in candles are shown as gaps. Match by mint/pool, never by ticker.
- Fallback when candles are unavailable: a line built from the polled `last` prices in the browser, labelled "since page opened".

## Tests (add alongside existing ones)

- Event capture: events are written for each stage; rejection reason is preserved verbatim; UNKNOWN security stays UNKNOWN; a DB write failure does not affect the scan loop or any decision.
- Retention: old rows are pruned, schema migration is idempotent and non-destructive.
- `/api/scanner`: method/param validation, limit cap, filters, pagination.
- `/api/ohlcv`: input validation, cache hit, rate cap, 429 backoff, error shape (no fake candles).
- `/api/state` stays backward compatible (all existing keys present).
- Existing GUI tests still pass.

## Acceptance criteria

- [ ] Scanner page shows what the engine actually discovered and evaluated, with exact rejection reasons.
- [ ] UNKNOWN / stale / provider-unavailable data is never shown as zero or safe.
- [ ] Each open position can show a real-data chart or a clearly labelled fallback.
- [ ] Charts match by mint/pool; entry marker matches the position's entry price.
- [ ] Outbound candle requests respect the cap; no rate-limit storm.
- [ ] No strategy/ML/risk/execution change; PAPER/DEMO unchanged; no transaction signed or sent.
- [ ] No data deleted; migrations additive; existing and new tests pass.

## Final report must include

Audit findings; files changed; migrations added; endpoints added/changed; tests run and results; known limitations (candle gaps for very new tokens, free-tier limits); confirmation that PAPER/DEMO stayed active and no real transaction was signed or sent.
