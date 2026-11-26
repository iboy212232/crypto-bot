# CryptoBot UI 2.0 + Wallet Intelligence & Copy-Trading Roadmap

**Implementation brief for OpenCode**  
**Project:** CryptoBot (existing repository; inspect current branch before editing)  
**Design direction:** Axiom-inspired Solana trading terminal, with CryptoBot's own identity  
**Budget:** FREE ONLY for the initial implementation  
**Trading mode during implementation and validation:** PAPER / DEMO ONLY  
**Priority:** Preserve the existing trading engine, risk controls, ML pipeline, data history and security gates.

---

## 0. Mission and non-negotiable rules

Rework the existing CryptoBot WebGUI into a modern, dense, dark trading terminal inspired by the usability and information layout of Axiom-style Solana terminals. Do not copy Axiom branding, proprietary assets, source code or exact design. Create a distinct CryptoBot identity.

The UI should make the bot observable: the user must be able to see what the scanner discovers, what the strategies evaluate, why tokens pass or fail, what the bot currently holds, how each position is performing, which wallets are followed, what those wallets do, and which copy-trading signals are generated.

This is a coordinated UI + backend observability + wallet intelligence project. Do not implement this as a frontend-only mockup.

### Hard constraints

1. FREE ONLY. Do not require subscriptions, paid APIs, paid chart services or paid RPC plans.
2. Optional free-tier API keys may be supported, but the bot must clearly show when a provider requires a key and must not silently switch to a paid endpoint.
3. No live trading activation. Keep `LIVE_MODE` unchanged and PAPER/DEMO as the required validation mode.
4. No real copy-trading execution, transaction signing, wallet custody or fund movement in this project.
5. Existing copy-trading remains advisory/paper-only. `COPY_AUTO_COPY` must remain disabled by default; if enabled in paper mode it may only create simulated/advisory records.
6. Never ask the user to paste a private key or seed phrase for wallet tracking. Followed wallets are public addresses only.
7. Never weaken token security checks. RPC/provider failure must remain `UNKNOWN` / unavailable and fail closed wherever security verification is required.
8. Do not change strategy entry/exit rules, ML training/prediction behavior, position sizing, stop-loss logic, risk limits, or execution semantics as part of the UI project.
9. Preserve existing SQLite data, trade history, paper positions, wallet snapshots, copy signals, ML data and configuration. Additive migrations only.
10. No fabricated data. UI values must come from real backend state or be explicitly labelled as demo placeholders in development only.
11. Do not run destructive migrations, reset databases, overwrite `.env`, or delete user data.
12. Keep secrets masked in the UI and never return private keys, API secrets or full sensitive config values from API endpoints.

---

## 1. Repository reconnaissance — mandatory Phase 0

Before editing, inspect the current repository and report exact files, classes, functions, endpoints, tests and data flow. Do not assume this document's file paths still match the active branch; verify them.

The uploaded project archive was inspected and already contains a meaningful foundation:

- `gui/app.py` — embedded WebGUI, state payload and HTTP API.
- `dex_bot.py` — main bot process and periodic `copy_tick()` loop.
- `ml/ml_base/wallet.py` — provider-agnostic read-only wallet adapters, snapshots and `WalletTracker`.
- `ml/ml_base/copy_trading.py` — `CopyWatchlist`, snapshot-difference signal detection, persisted signals and paper/advisory `CopyTrader`.
- `ml/ml_base/kol.py` — KOL/smart-money signal and consensus functionality.
- `ml/ml_base/onchain.py` — on-chain provider resilience primitives and data adapters.
- `ml/tests/test_wallet.py`, `ml/tests/test_copy_trading.py`, `ml/tests/test_kol.py`, `ml/tests/test_gui.py` and other ML tests.

### Existing behavior confirmed in the uploaded archive

1. The dashboard can import and remove public Solana addresses in a local watchlist, with labels `smart_money`, `kol`, and `whale`.
2. `gui/app.py` exposes watchlist data and a read-only `copy_trading` summary/signals object through `/api/state`.
3. The dashboard currently renders a followed-wallet list and the configured main wallet snapshot/holdings.
4. `dex_bot.py` has a `copy_tick()` method, called periodically using `COPY_TICK_SEC` (default 60 seconds in the inspected source).
5. `copy_tick()` fetches snapshots for enabled followed wallets and compares them with prior in-memory snapshots.
6. `detect_copy_signals()` can infer potential buy/sell/activity signals from snapshot changes. Current inference is coarse: newly appearing holdings, disappearing holdings, and increased transaction counts. Signals are low confidence by default and may not include a transaction signature.
7. Signals are persisted in SQLite (`copy_signals`). Watchlist entries are stored in `copy_watchlist`.
8. `CopyTrader` is explicitly paper/advisory-only in the inspected implementation. It does not sign or send transactions.
9. `COPY_AUTO_COPY` defaults to false. When enabled in the current implementation, it marks eligible signals as paper-copied/advisory; it is not a real swap executor.
10. The frontend obtains `copy_trading` in its state payload, but the inspected JavaScript does not appear to render a dedicated copy-trading signal feed/panel. Verify this in the current branch.
11. Important correctness risk to investigate: `dex_bot.py` stores `_copy_prev` in memory and initializes it empty. On process start, a wallet's first snapshot may be compared against no baseline and existing holdings could be misclassified as new buys. Verify exact current behavior and fix using a persisted baseline/first-snapshot seeding rule before showing or acting on signals.
12. Wallet import does not itself fetch wallet history; polling is performed by the bot loop. UI wording must make that distinction clear.

### Phase 0 output

Produce a short audit before implementation:

- Current frontend architecture and rendering method.
- Existing `/api/state` payload schema and all relevant endpoints.
- Scanner pipeline and where candidate/rejection/strategy events can be captured safely.
- Position/trade data sources and whether reliable historical candle data is already available.
- Wallet polling lifecycle, snapshot persistence and provider behavior.
- Copy-signal limitations, false-positive risks and baseline behavior.
- Existing tests and gaps.
- A file-by-file implementation plan.

Do not create a second bot process or a separate external wallet-monitoring application. Wallet tracking and copy-trading observability belong inside CryptoBot.

---

## 2. Target UI architecture and navigation

Create a responsive, dark, information-dense terminal with compact tables, clear hierarchy, keyboard-friendly controls and configurable panels. It should feel like a professional Solana trading terminal, not a generic admin template.

### Primary navigation

1. **Overview** — bot status, paper balance, PnL, open positions, scanner activity, provider health and recent events.
2. **Live Scanner** — all discovered pools/tokens and their current evaluation state.
3. **Token Detail / Charts** — selected token chart, metrics, trades, signals and decision history.
4. **Open Positions** — current paper positions, per-position PnL and chart links.
5. **Trade History** — closed/open trades, entry/exit reasons, fees and realized PnL.
6. **Wallets** — followed wallet watchlist, wallet profiles, activity timeline and holdings changes.
7. **Copy Trading** — detected wallet actions, signal confidence, paper-copy simulation and performance analytics.
8. **KOL / Smart Money** — wallet labels, multi-wallet consensus, token accumulation/distribution.
9. **Strategies & ML** — strategy activity, model version, predictions, confidence and outcomes; no strategy editing unless already supported.
10. **Security & Risk** — token checks, provider-unavailable states, risk status and rejection reasons.
11. **Infrastructure** — RPC providers, GeckoTerminal, DexScreener, rate limits, latency, retries and failover.
12. **Settings** — existing settings plus safe UI preferences and provider configuration.

### Global terminal elements

- Persistent top bar: PAPER/DEMO mode, bot process state, uptime, last scan, active RPC provider, data-provider status.
- Compact portfolio strip: paper equity, daily PnL, open positions, realized/unrealized PnL.
- Global search by token ticker, mint address, pool address and followed wallet address.
- Toasts/alerts for provider outage, failed security verification, wallet activity and bot stopped state.
- Responsive layout: desktop multi-column first; tablet/mobile stacked panels with no clipped tables.
- User-selectable density and optional hide/show panels if feasible.

---

## 3. Overview dashboard

Display actual backend values only:

- Bot running/stopped state and current mode.
- Paper portfolio balance/equity.
- Realized and unrealized PnL (USD and SOL where valid).
- Open positions count.
- Trades today and recent win/loss statistics, with sample size.
- Scanner throughput: pools fetched, unique tokens, evaluated, rejected, shortlisted, entered.
- Last successful scan and scan duration.
- Current market-data provider and RPC provider health.
- Recent event stream: token discovered, evaluation completed, rejection, paper entry, paper exit, wallet signal, provider failover.

Clearly label stale data. If a value is unavailable, show `Unknown` / `Unavailable`, not zero.

---

## 4. Live Scanner — what CryptoBot is actually scanning

Create a dedicated scanner table and token detail view. It must represent the real scanner pipeline, not a separately invented token feed.

### Required scanner columns

- First seen / discovery time.
- Token name and ticker, if metadata is available.
- Mint address and pool address (copyable; shortened display with full value on click).
- Discovery source (GeckoTerminal, DexScreener, GMGN, other actual adapter).
- Pair/base/quote metadata where available.
- Pool age.
- Price and price change (5m/1h/24h only where source provides it).
- Liquidity and market cap/FDV (distinguish market cap from FDV; show source/time).
- Volume and buy/sell counts (with timeframe labels).
- Buy/sell flow metrics, if actually calculated by the engine.
- Strategy candidates/strategy that evaluated the token.
- ML score/prediction and model version, only if a real prediction exists.
- Security status: PASS / FAIL / UNKNOWN / NOT CHECKED.
- Current decision: DISCOVERED / EVALUATING / WATCH / APPROVED / REJECTED / ENTERED / EXPIRED.
- Exact rejection/approval reasons.

### Scanner filters

- Source, age, liquidity, volume, market cap, strategy, security status, decision status.
- Search by mint/pool/ticker.
- Sortable columns and pagination/virtualized rows for high-volume scans.
- Saved filters if easy to implement.

### Decision transparency

For each candidate, show a chronological trace:

1. Discovery event and source.
2. Market data received (include timestamp and source).
3. Each strategy evaluation and result.
4. Risk/security checks and their explicit statuses.
5. ML prediction and model version, if used.
6. Final decision and exact reason.
7. If entered: paper execution record and position ID.

Capture events at existing engine decision points with minimal overhead. Do not recompute or reinterpret strategy decisions in the UI.

### Rejected coins must remain visible

Keep a bounded, persisted or safely buffered recent rejection history. Include exact reason codes and distinguish hard security rejection from data unavailable, liquidity failure, strategy mismatch and ML filtering. Do not permanently store unbounded raw market payloads.

---

## 5. Charts for coins CryptoBot has bought

Every open position must link to a token detail page with a chart.

### Chart requirements

- Candlesticks with selectable timeframes (for example 1m/5m/15m/1h/4h where data supports them).
- Volume bars.
- Entry marker with entry timestamp and price.
- Exit/partial-exit markers from actual trade records.
- Current price and last update timestamp.
- Entry price, average entry, position size, remaining quantity.
- Stop-loss / take-profit levels only if the engine actually uses those values.
- Unrealized PnL and realized PnL shown separately.
- Trade/decision event markers.
- Token/pool address and source metadata.

### Data correctness

- Prefer existing market-data adapters and cached data.
- Inspect whether OHLCV history is already stored or can be obtained from existing free endpoints.
- If no historical candles are available, implement a clearly labelled lightweight candle aggregator from timestamped price observations, or show a line chart from available observations. Do not fabricate historical candles.
- Use a free charting library only if its license permits the intended use and it can be bundled locally. Avoid paid hosted chart services.
- Show gaps and stale data visibly. Never draw a continuous chart across missing intervals without indicating missing data.
- The chart must correspond to the actual pool/mint associated with the position, not merely a ticker match.

---

## 6. Open Positions and Trade History

### Open Positions table

- Token/ticker and mint.
- Entry time and position age.
- Average entry price.
- Current price and timestamp.
- Position size / remaining quantity.
- Unrealized PnL in USD and SOL.
- Realized PnL from partial exits.
- Strategy/arm responsible for entry.
- ML decision context at entry, if recorded.
- Current risk/exit state.
- Link to token chart and full decision timeline.

### Position detail

- Chart with entry/exit markers.
- Full execution and valuation history.
- Fees and slippage where known; unknown values must remain unknown.
- Entry and exit reasons.
- Risk checks and any provider-data gaps.

### Trade History

- Filter by date, token, strategy, outcome and paper/live mode.
- Include trade ID, position ID, entry/exit times, prices, quantities, fees, realized PnL and reason.
- Preserve existing CSV/SQLite sources and reconcile them rather than creating duplicate competing histories.

---

## 7. Wallet tracking — first-class CryptoBot subsystem

The existing wallet tracking modules should be extended and surfaced, not replaced by a separate app.

### Wallet watchlist management

- Add one or many public Solana addresses.
- Labels: KOL, smart money, whale, custom label if supported safely.
- Notes, enabled/disabled state, added date and last checked time.
- Remove/unfollow and pause/resume tracking.
- Validate base58 public addresses and reject malformed input.
- Never accept or request seed phrases/private keys for followed wallets.
- Show source/provider and confidence/coverage for each wallet snapshot.

### Wallet profile

For each followed wallet display, where data is available:

- Address and labels.
- SOL balance and USD estimate with timestamp/source.
- Token holdings and balance changes.
- Recent transactions with signature links where available.
- Recent buys, sells, transfers and unknown movements.
- Realized/unrealized PnL and win rate only if provider data is complete enough; otherwise mark unavailable.
- Activity frequency and last activity.
- Data confidence and missing fields.

### Followed wallet activity feed

Show a unified chronological stream:

- Wallet bought token.
- Wallet sold/reduced token.
- Wallet received token.
- Wallet transferred token out/in.
- New token holding detected.
- Holding disappeared (potential sell, not guaranteed).
- Balance changed.
- Transaction observed but action could not be classified.

Each event should include wallet, token/mint, direction, amount, USD value if reliable, timestamp, transaction signature/link if known, source, confidence and classification reason.

**Important:** a snapshot delta alone does not prove a swap. A holding disappearing may be a transfer, account closure, provider omission or sell. A new holding may be an incoming transfer, airdrop or buy. Only label a movement `BUY`/`SELL` when transaction-level evidence supports it. Otherwise use `POTENTIAL_BUY`, `POTENTIAL_SELL`, `TRANSFER`, or `UNKNOWN`.

---

## 8. Copy Trading — inside CryptoBot, staged and safe

### Existing copy-trading foundation

The inspected project already includes:

- `CopyWatchlist` and SQLite `copy_watchlist`.
- `CopySignal` and SQLite `copy_signals`.
- `detect_copy_signals()` comparing wallet snapshots.
- `CopyTrader` with paper/advisory behavior.
- `dex_bot.py::copy_tick()` polling followed wallets.
- `COPY_TICK_SEC`, `COPY_CONFIDENCE_MIN`, `COPY_AUTO_COPY` configuration.

Do not duplicate these components. Audit and improve them.

### Critical correctness work before UI exposure

1. **First-snapshot baseline:** inspect `_copy_prev` initialization and persistence. On first observation of a wallet, save a baseline and do not emit buy signals for every pre-existing holding. After restart, restore the last snapshot or seed a new baseline safely.
2. **Persistent event identity:** prevent duplicate signals across restarts/retries. Use transaction signature + instruction/index when available; otherwise a deterministic fingerprint of wallet, mint, action, amount/balance delta and observation window. Enforce database uniqueness/idempotency.
3. **Movement classification:** distinguish swap, transfer, mint/airdrop, account closure, provider omission and unknown. Snapshot-only inference must remain low confidence.
4. **Partial position changes:** detect meaningful balance increases/decreases, not only mint appearing/disappearing. Use token account totals and decimals correctly.
5. **Transaction-level verification:** where free data sources permit, fetch and parse signatures/transactions to confirm swap direction and token amount. If transaction parsing is unavailable, do not claim a confirmed buy/sell.
6. **Provider coverage:** store provider, timestamp, freshness, missing-field list and confidence. A failed provider fetch must not be interpreted as a zero balance or a sell.
7. **Rate limiting:** wallet polling across many followed addresses must respect provider request budgets. Use bounded concurrency, per-provider rate limits, jitter and backoff. Do not spawn one unbounded request per wallet.
8. **First baseline / stale data UI:** distinguish `BASELINING`, `MONITORING`, `STALE`, `PROVIDER_UNAVAILABLE`, `PAUSED`.
9. **No silent signal promotion:** never upgrade low-confidence snapshot inference to confirmed trade without transaction evidence.

### Copy Trading page

Build a dedicated page with:

- Followed wallet count and enabled count.
- Last poll time, next poll estimate and provider status.
- Latest wallet movements.
- Confirmed swaps vs potential snapshot changes.
- Signals grouped by wallet/token/action/confidence.
- Signal timeline with transaction signature link when known.
- Filter by wallet, label, token, action, confidence and date.
- Copy eligibility state and explicit reason why a signal is or is not eligible.
- Paper-copy history and simulated PnL, clearly separated from actual wallet performance.

### Paper-copy simulation (allowed in this project)

- Keep it disabled by default.
- If explicitly enabled by the user, create simulated paper entries/exits only, using existing paper portfolio accounting and risk limits.
- Do not use the followed wallet's raw position size as a direct sizing instruction. Apply configured paper risk/position limits.
- Simulate latency, price impact and slippage conservatively using available quote/market data. If no reliable quote exists, do not simulate an executable fill.
- Record source wallet, source event, observed timestamp, bot decision timestamp, simulated fill price, slippage assumption, fees assumption and reason.
- Prevent duplicate paper entries for the same source event.
- Keep paper-copy PnL separate from strategy PnL and the followed wallet's reported PnL.
- Never call Jupiter swap execution or any signing/sending code from the copy-trading subsystem in this roadmap.

### Future live copy-trading (OUT OF SCOPE)

Real-money copy trading is not part of this implementation. Do not build, enable, stub or silently prepare a path that can send real transactions. A future separate project would require explicit user approval, separate security review, hard risk limits, transaction simulation, idempotency, signer isolation and a dedicated live-mode gate.

---

## 9. KOL / Smart Money consensus

Inspect and surface existing `ml/ml_base/kol.py` rather than rebuilding it.

Show:

- Which tracked wallets bought/sold a mint.
- Number of unique wallets on each side.
- Net direction and consensus strength.
- Consensus window and signal age.
- Wallet labels and confidence.
- Top tokens by current buy/sell consensus.

Rules:

- Transfers must not be counted as buys/sells.
- Avoid double-counting repeated snapshots from the same wallet.
- Display sample size and unique wallet count.
- Consensus is an informational signal, not an automatic trade instruction.
- Do not silently change current strategy weights or ML inputs.

---

## 10. Backend API and event architecture

Extend existing `gui/app.py` endpoints and state model consistently. Keep current API compatibility where practical.

### Suggested read endpoints

- `GET /api/state` — preserve current top-level fields; add versioned structured subobjects.
- `GET /api/scanner` — paginated candidate rows and filter metadata.
- `GET /api/tokens/{mint}` — token detail and available market data.
- `GET /api/tokens/{mint}/candles?interval=...` — real OHLCV or explicitly labelled aggregated observations.
- `GET /api/positions` — open position details.
- `GET /api/trades` — paginated trade history.
- `GET /api/wallets` — followed wallet records and monitoring status.
- `GET /api/wallets/{address}` — profile, holdings and latest snapshot.
- `GET /api/wallets/{address}/activity` — movement timeline.
- `GET /api/copy/signals` — persisted copy signals with filters.
- `GET /api/copy/summary` — counts and paper simulation summary.
- `GET /api/kol/consensus` — existing consensus output.
- `GET /api/providers/health` — RPC and market-data provider status.

### Suggested write endpoints

- `POST /api/watchlist` — retain existing add/remove compatibility; add safe enable/disable and notes only after validation.
- `POST /api/wallets/poll` — optional manual refresh with rate limit and clear busy state.
- `POST /api/copy/paper/enable` — explicit paper-only toggle; must reject if mode is not PAPER/DEMO.
- `POST /api/copy/paper/disable` — stop paper-copy simulation.

All write endpoints:

- Require existing CSRF/custom header protections and input validation.
- Enforce body-size limits.
- Never accept private keys or transaction payloads.
- Do not expose arbitrary filesystem/config writes.
- Must return structured errors and request IDs.

### Live updates

Prefer Server-Sent Events (SSE) or a lightweight polling approach compatible with the current standard-library HTTP server. Do not introduce a heavyweight service without need.

- Stream scanner, position, wallet movement, copy signal and provider-health events.
- Use reconnect/backoff and event IDs.
- If SSE is too invasive, poll `/api/state` and targeted endpoints at a sensible interval with ETags/last-updated timestamps.
- Avoid refreshing all large tables every second.

### Event model

Use a common event schema where possible:

- `event_id`
- `event_type`
- `ts` (UTC epoch/ISO consistently)
- `entity_type` and `entity_id`
- `source`
- `status`
- `confidence`
- `summary`
- `details` (bounded structured JSON)
- `correlation_id`

Persist only events needed for audit/history. Add retention limits and indexes. Avoid unbounded database growth.

---

## 11. Free-only infrastructure and market data integration

Coordinate with the separate reliability task `CRYPTOBOT_FREE_RPC_RELIABILITY_IMPLEMENTATION.md` if it is present in the repository or supplied to OpenCode. Do not duplicate its implementation blindly; reconcile the two plans and create one provider abstraction.

### Requirements

- Free endpoints only during this phase.
- Helius, Alchemy, Ankr, Chainstack, public Solana RPC or other provider may be used only after current free-tier terms and Solana method support are verified by the developer/user.
- Do not hardcode a paid endpoint or assume an advertised allowance is unlimited.
- Keep API keys optional and masked.
- Provider health must be per capability: basic RPC, transaction history, token accounts, websocket/log subscriptions, etc. A provider may support one capability but not another.
- Use bounded polling. Free RPCs often have strict limits; do not promise high-frequency wallet monitoring.
- Prefer polling intervals configurable by user; initial default can remain the existing `COPY_TICK_SEC` unless measurements justify a safe adjustment.
- For wallet monitoring, batch requests where provider methods support it and apply rate limiting/backoff.
- GeckoTerminal and DexScreener are market-data sources, not Solana RPC substitutes. Their failures must be reported separately.
- Do not use a public RPC fallback for a security decision if the required method/data is unavailable or untrusted; return UNKNOWN and fail closed.

### Free-tier honesty

In the UI show configured provider, current provider, last success, last error, request rate/usage estimates if available, and capability status. Never display made-up remaining credits or claim a free plan is unlimited.

---

## 12. UI design and interaction details

### Visual style

- Dark neutral base, restrained accent colors, compact typography and dense data tables.
- Clear green/red only for meaningful positive/negative or buy/sell states; yellow for warnings; grey for unknown/disabled.
- High contrast and readable numeric alignment.
- Distinct CryptoBot branding.
- Avoid excessive glow, gradients, oversized cards and decorative charts.
- Axiom-inspired workflow density, not a pixel-for-pixel clone.

### Interaction requirements

- Click token row -> token detail/chart.
- Click position -> position detail/chart.
- Click followed wallet -> wallet profile/activity.
- Click copy signal -> source wallet, token, source transaction and evidence.
- Copy full mint/address/transaction signature to clipboard.
- Filters must operate on actual returned data.
- Buttons must perform real actions or be clearly disabled with an explanation.
- Confirm destructive actions such as removing a followed wallet if there are associated alerts/records; removal must not delete historical signals.
- Provide empty states, loading states, stale states, provider outage states and permission/error states.

### Security UI

- Mask API keys and private configuration values.
- Never show or store seed phrases/private keys for followed wallets.
- Clearly separate the bot's own execution wallet configuration from public followed-wallet addresses.
- Keep PAPER/DEMO badge persistent.
- Do not add a one-click LIVE toggle as part of this work.

---

## 13. Implementation phases

### Phase 0 — Audit and baseline

- Inspect current branch, tests, GUI and data flow.
- Record current test results before modifications.
- Verify exact copy-trading lifecycle and provider methods.
- Verify `_copy_prev` restart behavior and first-snapshot bug risk.
- Identify whether candle data exists and its source.
- Produce file-by-file implementation plan.

**Gate:** no edits until audit is complete and no existing functionality is misunderstood.

### Phase 1 — Correctness and data foundation

- Fix wallet baseline seeding/persistence.
- Prevent duplicate copy signals.
- Improve movement classification and confidence.
- Add bounded event persistence / event IDs.
- Add scanner decision event capture at existing engine decision points.
- Add position/trade API serializers using existing records.
- Add data freshness/source metadata.

**Gate:** tests prove no false buy/sell from missing provider data or first baseline; no duplicate signal after restart.

### Phase 2 — Backend APIs and UI data contracts

- Extend `/api/state` compatibly.
- Add scanner, token, chart, positions, trades, wallets, copy signals and provider health endpoints.
- Validate every payload and avoid secret leakage.
- Add pagination and bounded result sizes.

**Gate:** API tests, schema tests and existing GUI tests pass.

### Phase 3 — UI shell and Axiom-inspired layout

- Add navigation and persistent status bar.
- Build overview dashboard.
- Add responsive layout, compact tables and common components.
- Preserve current settings/start/stop behavior.

**Gate:** no regression in existing controls or setup flow.

### Phase 4 — Scanner, positions and charts

- Implement Live Scanner and filters.
- Implement token detail pages and charts from real data.
- Implement open positions and trade history.
- Show entry/exit markers and decision timelines.

**Gate:** chart prices and markers reconcile to actual backend data; no fabricated candles.

### Phase 5 — Wallet tracking and copy-trading UI

- Implement wallet list/profile/activity.
- Render existing persisted copy signals in a dedicated page.
- Add confirmed vs potential movement labels.
- Add paper-copy simulation controls, disabled by default.
- Surface KOL consensus.

**Gate:** all displayed movements trace to a source snapshot/transaction; paper simulation cannot call live execution.

### Phase 6 — Provider health and performance

- Add provider capability health display.
- Integrate with free-only RPC reliability implementation.
- Add bounded polling, rate limits, backoff and provider failover visibility.
- Optimize frontend refresh and backend queries.

**Gate:** provider outage shows UNKNOWN/stale rather than zero; no rate-limit storm under a large watchlist.

### Phase 7 — Paper-mode validation and polish

- Run bot in PAPER/DEMO mode.
- Validate scanner events, positions, charts, wallet tracking and copy signals.
- Validate reload/restart persistence.
- Validate browser console, responsiveness and accessibility.
- Produce screenshots or a concise UI test report.

**Gate:** all acceptance criteria below pass. Do not enable live trading.

---

## 14. Test plan

### Wallet tracking tests

- Valid/invalid public address validation.
- Add/remove/disable/enable wallet.
- First snapshot seeds baseline without false buy signals.
- Restart restores baseline and does not create duplicate events.
- Provider timeout/429/5xx/DNS failure does not create zero balances or false sells.
- Partial balance increase/decrease classification.
- Transfer/airdrop/account closure/provider omission classification.
- Stale data is marked stale.
- Large watchlist respects rate limit and bounded concurrency.

### Copy-trading tests

- Only enabled watched addresses generate signals.
- New holding and removed holding are potential movements unless transaction evidence confirms swap.
- Transaction-level swap classification with fixtures.
- Transfer does not count as buy/sell.
- Duplicate transaction and duplicate poll do not create duplicate signal.
- Signal persistence and restart behavior.
- Paper-copy disabled by default.
- Paper-copy only creates simulated records.
- No call to Jupiter swap, signer, keypair loader or transaction send path from copy module.
- LIVE mode rejects paper-copy enablement if policy requires PAPER/DEMO only.

### Scanner and chart tests

- Scanner candidates originate from real engine data.
- Rejection reason preserved.
- Security UNKNOWN remains distinct from FAIL and PASS.
- Token chart uses matching mint/pool, not ticker-only matching.
- Candle gaps/stale data represented honestly.
- Entry/exit markers reconcile with trade records.
- PnL matches existing accounting.

### GUI/API tests

- Existing `/api/state`, `/api/setup`, `/api/start`, `/api/stop`, `/api/watchlist` behavior remains compatible.
- New endpoints validate methods, headers, body size and input types.
- Secrets never appear in JSON, logs or rendered HTML.
- UI loading/error/empty/stale states work.
- Filters and pagination operate correctly.
- Mobile/tablet layout does not clip critical data.

---

## 15. Acceptance criteria

The project is complete only when all are true:

- [ ] WebGUI has a distinct Axiom-inspired CryptoBot terminal layout.
- [ ] Existing bot controls and setup behavior still work.
- [ ] Overview uses real bot metrics.
- [ ] Live Scanner shows what the engine actually discovered and evaluated.
- [ ] Rejected candidates and exact reasons are visible.
- [ ] Each open position has a real-data chart or clearly labelled available-data fallback.
- [ ] Entry/exit markers reconcile to real paper trade records.
- [ ] Trade history and PnL reconcile with existing accounting.
- [ ] Followed wallets are managed inside CryptoBot.
- [ ] Wallet profiles and followed-wallet movements are visible.
- [ ] Confirmed swaps are distinguished from potential snapshot changes and transfers.
- [ ] Copy-trading signals are visible in a dedicated page.
- [ ] First-snapshot baseline does not generate false buy signals.
- [ ] Restart does not duplicate wallet movement/copy signals.
- [ ] Paper-copy simulation is optional, disabled by default and never sends transactions.
- [ ] KOL/smart-money consensus is visible with sample size and confidence.
- [ ] Free-only provider status and outages are visible.
- [ ] Unknown/stale/provider-unavailable data is never displayed as zero or safe.
- [ ] No paid provider requirement or paid subscription is introduced.
- [ ] No live trading, signing or real copy-trading is enabled.
- [ ] All existing and new tests pass.
- [ ] No user data, trade history, database or `.env` values were deleted/overwritten.

---

## 16. Required OpenCode working instructions

1. Start with Phase 0. Read the actual repository, not just this roadmap.
2. Check git status and current branch. Do not discard user changes.
3. Run existing tests and record baseline failures before editing.
4. If `CRYPTOBOT_FREE_RPC_RELIABILITY_IMPLEMENTATION.md` is also provided, reconcile overlapping provider/backend work into one implementation plan. Do not create two competing RPC managers or duplicate health systems.
5. Implement in small phases with tests after each phase.
6. Do not make broad unrelated refactors.
7. Do not alter trading strategy/ML behavior or risk parameters.
8. Do not add paid dependencies/services.
9. Do not enable live execution or real copy-trading.
10. If an existing module cannot support a requested metric, show it as unavailable and report the gap rather than inventing data.
11. Preserve database compatibility; use additive migrations and backups before schema changes.
12. At the end, provide:
    - files changed;
    - migrations added;
    - tests run and results;
    - endpoints added/changed;
    - UI pages implemented;
    - known limitations/free-tier constraints;
    - confirmation that PAPER/DEMO mode remained active;
    - confirmation that no real transaction was signed or sent;
    - any remaining manual setup required from the user.

**Do not claim completion based on a static mockup. The UI must be connected to the real CryptoBot engine and its persisted data.**
