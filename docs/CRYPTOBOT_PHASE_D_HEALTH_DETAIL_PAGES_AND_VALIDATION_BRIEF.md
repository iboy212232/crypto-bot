# CryptoBot UI 2.0 – Phase D: Provider health, detail pages, performance, paper validation

**For OpenCode.** Prerequisites: Phases A, B and C are done. Start a new branch from the Phase C branch: `ui-2.0-phase-d`. Background: `CRYPTOBOT_UI_2_0_AND_WALLET_COPY_TRADING_ROADMAP.md` (sections 6, 11, 13 Phases 6–7, 15). If `CRYPTOBOT_FREE_RPC_RELIABILITY_IMPLEMENTATION.md` exists in the repo, reconcile with it: **one provider abstraction and one health system, never two competing ones.** The rules in this brief win on conflict.

Work in the small steps below. Stop after each step, run tests, report. Do not start a step until the previous one passes.

## Hard rules

1. FREE ONLY. No paid APIs or services. API keys optional and masked. Do not assume a free tier is unlimited; verify current free-tier terms and Solana method support before relying on any provider.
2. PAPER/DEMO only. Do not touch `LIVE_MODE`, signing, swaps or `.env`. Never enable live trading or real copy trading.
3. Do not change strategy, ML, risk, sizing, stop-loss or execution semantics.
4. No fabricated data. Provider outage, stale or missing data is `UNKNOWN`/stale, never zero, never "safe". Do not display made-up remaining credits or claim a plan is unlimited.
5. Additive SQLite migrations only, with a backup copy before any schema change. Never delete or reset data. Reconcile existing CSV/SQLite trade sources instead of creating a second competing history.
6. Treat all provider/token/wallet text as untrusted: validate inputs, escape output, cap sizes. No secrets in JSON, logs or HTML.
7. Keep all existing endpoints and `/api/state` keys compatible.
8. No broad refactors. If a module cannot support a requested metric, show it as unavailable and report the gap.
9. If a rule blocks the task as written, stop and report the conflict. Do not work around or loosen a rule on your own.

## Step 0 – Audit (report before editing)

Read the real code and report:

- Current provider/RPC code: how many provider paths exist, what `rpc_health` reports, rate limiting/backoff already present, where failover happens (if at all).
- Which capabilities exist per provider: basic RPC, transaction history, token accounts, market data (GeckoTerminal, DexScreener), websocket/log subscriptions.
- Current polling loops and intervals (scanner, copy tick, wallet polling, GUI refresh), and request counts per cycle for a small vs large watchlist.
- Existing trade records: where paper trades live (CSV/SQLite), how PnL is computed, what fields exist (fees, slippage, entry/exit reasons).
- Baseline test results for `tests`, `ml/tests`, and all tests added in phases A–C.

## D1 – Provider health (per capability)

- Extend `rpc_health` (no removed keys) into a per-capability model: for each provider and capability store configured/current provider, last success, last error (short, no secrets), consecutive failures, rate-limit/backoff state, and a status of `OK` / `DEGRADED` / `DOWN` / `UNKNOWN`.
- GeckoTerminal and DexScreener are **market-data sources, not RPC substitutes**; report their health separately from Solana RPC.
- A provider may support one capability and not another; never show it as globally healthy.
- Failover must be visible: which provider served which capability and when it switched. A public-RPC fallback must **not** be used for a security decision if the method/data is unavailable or untrusted; return `UNKNOWN` and fail closed, as today.
- Request-rate/usage estimates only from what the bot actually counted. No invented quotas.
- UI: a Provider Health panel (Overview card plus a full table in Security / On-chain or Settings) with a status badge per capability, last success/error ages, and stale flags. Same badge and dense-table style as earlier phases.
- Tests: outage shows UNKNOWN/stale; recovery clears it; per-capability independence; no secret appears in the payload; failover recorded.

## D2 – Bounded polling and performance

- All polling loops use bounded concurrency, configurable intervals (defaults = current values unless measured otherwise), jitter, exponential backoff on 429/5xx, and a global per-provider request budget. A large watchlist (e.g. 50+ wallets) must **not** cause a rate-limit storm: batch where the provider supports it, otherwise spread requests across the interval.
- Backend: add indexes (additive) for the new event/signal/trade tables where queries are slow; cap result sizes; cache `/api/state` sub-computations for a short TTL if profiling shows a hot spot. Report before/after numbers, do not guess.
- Frontend: refresh only visible views, avoid re-rendering unchanged tables, pause refresh when the tab is hidden, keep scroll position and open drawers/selections across refreshes.
- Tests/measurements: request counts per cycle with a large simulated watchlist stay under the budget; 429 triggers backoff; state endpoint latency recorded.

## D3 – Token detail and Trade History pages

- **Token detail page** (opened from Scanner, Open Positions, Copy Trading or search): token identity (mint, pool, display name), latest market data with source and age, chart (reuse Phase B), the scanner decision timeline for this token (discovered, evaluated, rejected/shortlisted/entered with exact reasons), security status with `UNKNOWN` kept distinct, any tracked-wallet activity and consensus on this token.
- **Position detail:** chart with entry/exit markers, full execution and valuation history, entry and exit reasons, risk checks and provider-data gaps. Fees and slippage where known; **unknown stays unknown**.
- **Trade History view** (new sidebar entry or tab): filter by date, token, strategy, outcome and paper/live mode. Columns: trade ID, position ID, entry/exit times, prices, quantities, fees, realized PnL, reason. Pagination and capped sizes.
- Reconciliation: totals shown here must match the existing accounting (equity, realized PnL, win rate, trade counts on Overview). Add a test that sums the history and compares it with the Overview numbers from the same data. Reconcile the existing CSV/SQLite sources; do not create a duplicate competing history.
- Chart markers must come from real trade records, never from inferred points.

## D4 – Paper-mode validation and report

Run the bot in PAPER/DEMO for a meaningful period (at least several scan cycles, ideally a few hours) and verify:

- Scanner events are written and match what the engine did; rejected rows and exact reasons are visible.
- Open positions have real-data charts or labelled fallbacks; entry/exit markers reconcile to trade records.
- Wallet tracking and copy signals: restart produces no false or duplicate signals; copy trading is off by default; no code path sends a transaction.
- Provider outage simulation (block a provider, then restore): UI shows UNKNOWN/stale, then recovers.
- Reload and restart persistence of scanner events, signals and settings.
- Browser console has no errors; layout works at desktop, ~1100px and phone width (<900px); keyboard focus visible; contrast acceptable; icons have labels/titles.

Produce `UI_VALIDATION_REPORT.md` with: what was tested, how, results per area, screenshots (desktop + mobile) if tooling allows, failures found and fixed, known limitations. Do not claim anything passed that was not actually run.

## D5 – Final acceptance

Go through every item of the roadmap's section 15 checklist and mark pass/fail with evidence (test name, screenshot, or measured number). The UI must be connected to the real engine and persisted data, not a static mockup.

## Tests (add alongside existing ones)

- Provider health model, failover, per-capability status, secret masking.
- Bounded polling: request budget, backoff, large-watchlist simulation.
- Token detail, position detail and trade history endpoints: validation, pagination, caps.
- Reconciliation test: trade history totals vs Overview accounting.
- Security fail-closed regression: unavailable/untrusted method returns UNKNOWN, never PASS.
- `/api/state` backward compatibility; all Phase A–C tests and existing tests still pass.

## Acceptance criteria

- [ ] Provider health is per capability, shows failover, and never displays outages as zero or healthy.
- [ ] No rate-limit storm under a large simulated watchlist; backoff works.
- [ ] Token detail, position detail and trade history pages use real persisted data and reconcile with existing accounting.
- [ ] Unknown values (fees, slippage, security, wallet PnL) stay unknown everywhere.
- [ ] `UI_VALIDATION_REPORT.md` exists, is honest, and covers desktop and mobile.
- [ ] Roadmap section 15 checklist completed with evidence.
- [ ] No strategy/ML/risk/execution change; PAPER/DEMO unchanged; no transaction signed or sent; no paid dependency introduced.
- [ ] No data deleted; migrations additive; all tests pass.

## Final report must include

Audit findings; files changed; migrations; endpoints added/changed; UI pages implemented; tests run and results; performance measurements; known limitations and free-tier constraints; remaining manual setup for the user; confirmation that PAPER/DEMO stayed active and no real transaction was signed or sent.
