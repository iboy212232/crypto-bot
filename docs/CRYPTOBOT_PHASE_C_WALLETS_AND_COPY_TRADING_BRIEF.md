# CryptoBot UI 2.0 – Phase C: Wallets, Copy Trading (paper), Provider health

**For OpenCode.** Prerequisites: Phase A (terminal shell) and Phase B (scanner events, position charts) are done and merged or available. Start a new branch from the Phase B branch: `ui-2.0-phase-c`. Read `CRYPTOBOT_UI_2_0_AND_WALLET_COPY_TRADING_ROADMAP.md` for background, but the rules in this brief win if they conflict.

Work in the small steps below, stop after each one and run tests. Do not start a step until the previous one passes.

## Hard rules

1. FREE ONLY. No paid APIs or services. Optional free keys may be read from existing config but must never be required.
2. PAPER/DEMO only. Copy trading is **simulation only**. Do not touch `LIVE_MODE`, signing, swaps, or `.env`. Do not add any code path that sends a real transaction.
3. Do not change strategy entry/exit rules, ML, sizing, stop-loss, risk limits or execution semantics. Wallet tracking and copy simulation are observation + paper bookkeeping only.
4. No fabricated data. Anything not verifiable from on-chain or provider data is shown as `Unknown`/`Unavailable`, never `0`, never a guessed wallet PnL. Provider errors fail closed and are labelled stale.
5. Additive SQLite migrations only, with a backup copy before any schema change. Never delete or reset existing data.
6. Treat wallet addresses, token names and any text from providers as untrusted input: validate base58 addresses, escape all output, cap sizes. No secrets in JSON, logs or HTML.
7. Keep existing endpoints and behavior compatible, including the current `watched_wallets` and `copy_trading` fields in `/api/state`.

## Copy-trading rules (apply to C1–C3; all values are configurable, defaults conservative)

**Off by default.** A global `COPY_TRADING_ENABLED=false` switch and a per-wallet `copy_enabled=false` flag. A tracked wallet is **watch-only** until the user turns copying on for it. Changing either flag is logged with a timestamp.

**What counts as a valid signal**
- Only from a wallet with a completed, fresh baseline (C1). No baseline means no signal.
- Ignore signals older than a max age (default 60 s) or where the observed price has moved more than a max slippage (default 10%) from the price at detection.
- Ignore dust (below a min USD buy size), buys of the same token by the same wallet already copied (de-dupe by tx signature/slot), and tokens where the "wallet" is a pool, program or exchange address.
- Ignore wallets that buy and sell the same token within seconds (wash-style), and cap signals per wallet per hour.
- Optional consensus rule: require N distinct tracked wallets within a window before entering (default N=1, configurable).

**A signal never bypasses the bot's own gates.** The token must pass the same liquidity, age, security and risk checks as any normal entry. Security `UNKNOWN` or provider failure means skip with reason, exactly as in the scanner. Record the skip reason in the signal feed.

**Realistic paper fills.** Simulate the entry at the price observed when the signal was detected, plus modeled latency and slippage. Never fill at the tracked wallet's own entry price, which would make copy results look better than they could be in practice.

**Sizing and exposure.** Use the bot's existing fixed paper trade size. Do not scale with the tracked wallet's size. Add caps: max open copy positions, max exposure per wallet, max exposure per token, and a daily paper-loss cap that pauses copying for the rest of the day when hit.

**Exits.** Copy positions use the bot's own exit rules (stop, target, time). A "tracked wallet sold" event is recorded and shown, and may optionally trigger an exit, but it must never remove or delay a stop. Do not exit later than the bot's own rules would.

**Wallet quality.** A wallet with `Unknown` PnL is labelled `unverified` and stays watch-only unless the user explicitly enables it. Add an automatic cooldown that disables copying for a wallet after N consecutive paper losses (default 3) until the user re-enables it. Show per-wallet paper results so bad wallets are visible.

**Keep copy results separate.** Copy trades use their own arm name (e.g. `copy:<wallet label>`) and are shown separately from the main strategies. They must **not** feed the champion selection, ML training or memory lessons unless the user turns that on explicitly.

**Transparency.** Every signal is stored with: wallet, token (mint), detection time, observed price, decision (entered/skipped), exact reason, and the resulting paper trade id if any. Everything on the Copy Trading page is labelled `PAPER`.

## Why these rules exist (read this, do not "optimize" them away)

**Protect real money**
- *Paper-only, and a test that nothing signs or sends a transaction.* Copy signals come from other wallets, which can be bots, wash traders or bait wallets. A well-meaning change that wires a signal into live execution is the worst case, so a test must fail if any signing/swap function is ever called from the copy path.
- *No change to strategy, risk or execution logic.* UI and tracking work must not alter what the bot decides. A silent change would make paper results incomparable with earlier ones and nobody would know why.
- *Observation-only event capture.* A logging error or slow write in the scan loop could cause missed entries or exits. Wrap it so a failure there can never affect a trading decision.

**Protect against bad data**
- *`Unknown` instead of `0`; UNKNOWN security never shown as PASS; provider errors fail closed.* A zero or a PASS looks like a real, safe value. A failed check shown as fine would push the bot toward exactly the tokens it should avoid.
- *Baseline fix (C1) before any wallet UI.* Without it every restart treats existing holdings as new buys, and the Copy Trading page fills with false signals that look real.

**Protect the setup**
- *Additive migrations + backup first.* Existing paper-trade history is valuable for analysis. Additive changes cannot delete it.
- *Untrusted input, escaped output, size caps.* Token names, wallet labels and provider text come from outside. Scam tokens can contain HTML or script text, and the GUI renders it (and has an AI helper that may read it).
- *No secrets in JSON, logs or HTML.* The GUI is a plain HTTP server; anything it returns can be read by whoever can reach the port.
- *Free only.* Prevents adding a paid API or an unintended key dependency.

If a rule blocks the task as written, **stop and report the conflict**. Do not work around the rule or loosen it on your own.

## Step 0 – Audit (report before editing)

Read the real code, not this brief's names. Report:

- How tracked wallets are stored and polled today (`watched_wallets`, `copy_trading`, any wallet tracker module): data source, poll interval, what is persisted, what is only in memory.
- **Exactly how the first snapshot of a wallet is handled** after a restart or when a wallet is first added. Does the existing holdings set get treated as new buys?
- What the current copy-trading logic does with a detected buy (paper only? any live hook?), and which guards exist.
- Which free providers are used and their rate limits; what `rpc_health` already reports.
- Baseline test results for `tests` and `ml/tests`.

## C1 – Baseline fix (backend, no UI)

Goal: a restart or a newly added wallet never produces false buy signals.

- Persist per-wallet snapshots (additive table, e.g. `wallet_snapshots`: wallet, mint, amount, ts, source) and a per-wallet `baseline_ts`.
- On first sight of a wallet, store its holdings as baseline and emit **no signals**. After a restart, load the persisted snapshot instead of treating current holdings as new.
- A signal is created only when a holding appears or grows relative to a snapshot that is recent enough (configurable max age); a stale or missing baseline yields `no_signal: baseline_stale`, not a buy.
- De-duplicate signals by (wallet, mint, tx signature or slot).
- Tests: first add produces zero signals; restart produces zero signals; real new buy after baseline produces one signal; stale baseline produces none; duplicate poll produces one signal; provider failure produces no signal and a stale flag.

Stop here and report. Do not continue to C2 until these tests pass.

## C2 – Wallet pages

- `GET /api/wallets` and `GET /api/wallets/<address>` (validated address): list of tracked wallets with status (baselined / stale / error), last poll age, holdings count; detail with current holdings and recent activity (buys/sells with time, token, amount, price if known).
- Wallet PnL is shown **only if it can be computed from available data**; otherwise `Unknown`. Never estimate.
- UI in the existing Wallets view (`view-wl`): wallet table (label, address shortened with copy button, status badge, last activity, holdings, last poll age), detail drawer or panel with holdings and activity tables. Dense tables, sticky headers, scroll inside cards, same badge style as Phase A/B.
- Keep the existing add/remove watchlist controls working. Show validation errors for bad addresses.

## C3 – Copy Trading page (paper simulation)

- Replace the Copy Trading placeholder (`view-cp`) with: signal feed (time, wallet, token, action, baseline status), what the **paper** bot did with each signal (entered / skipped + exact reason, reusing the scanner reasons from Phase B), and resulting paper PnL for entered trades, labelled `paper`.
- Signals link to the token in the Scanner and, if a position is open, to its chart.
- A clear `PAPER / SIMULATION` badge on the page. No button anywhere that could trigger a live copy.
- Empty/error states: "No signals yet" vs "Wallet data unavailable" are different messages.

## C4 – KOL consensus and provider health

- Consensus: when several tracked wallets buy the same mint within a configurable window, show a consensus badge (count of wallets, time window) on the Scanner row and the Copy Trading feed. Computed only from persisted signals.
- Provider health panel (Overview or Settings): each data source (RPC, market data, wallet data) with last success, last error, rate-limit status and stale flag. Extend `rpc_health` without removing existing keys.

## Tests

- C1 tests as listed above.
- Endpoint validation for `/api/wallets*` (bad address, wrong method, size caps).
- Consensus window logic and de-duplication.
- No code path sends a transaction: add a test or assertion that copy simulation never calls any signing/swap function.
- `/api/state` stays backward compatible; all existing and Phase A/B tests still pass.

## Acceptance criteria

- [ ] Restarting the bot or adding a wallet produces no false buy signals.
- [ ] Wallet pages show real tracked data; unverifiable values are `Unknown`, never zero.
- [ ] Copy Trading is clearly paper-only and cannot trigger live execution.
- [ ] Copy trading is off by default, per-wallet opt-in, and every rule in the "Copy-trading rules" section is implemented and tested (stale signal, slippage cap, dust, de-dupe, security gate, exposure caps, daily loss cap, cooldown, separation from champion/ML).
- [ ] Consensus badges and provider health come from persisted/observed data only.
- [ ] No strategy/ML/risk/execution change; PAPER/DEMO unchanged; no transaction signed or sent.
- [ ] No data deleted; migrations additive; all tests pass.

## Final report must include

Audit findings (especially the first-snapshot behavior before the fix); files changed; migrations; endpoints added/changed; tests run and results; known limitations (provider rate limits, wallets with sparse history); confirmation that PAPER/DEMO stayed active and no real transaction was signed or sent.
