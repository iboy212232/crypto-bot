# CryptoBot — Repair, Hardening & Verification Plan

**Purpose:** Give OpenCode (including smaller/cheaper coding models) a safe, staged plan to repair the existing CryptoBot codebase, improve correctness, and verify changes without unnecessary rewrites.

**Operating rule: PAPER/DEMO ONLY.** Do not enable live trading, submit real swaps, move funds, or change wallet permissions during this work. Do not put secrets in prompts, logs, commits, or generated reports.

---

## 0. Instructions for OpenCode — read before changing anything

You are modifying an existing project, not building a new bot. Preserve its architecture and working behavior unless a specific task requires a change.

1. Start by inspecting the repository, current branch, working tree, project instructions, dependency files, configuration, and tests. Do not assume the audit below still matches the current code; verify every finding against the current source.
2. **Do not overwrite user changes.** If the working tree is dirty, identify the changes and work around them. Never run destructive cleanup or reset commands.
3. Do not print, read aloud, copy, or include `.env`, `.env.*`, private keys, seed phrases, keypair JSON, database contents, or credential backups in reports. Check only whether secret files are tracked or accidentally included; redact all values.
4. Keep credentials and wallet signing isolated. Never request a seed phrase or private key from the user.
5. Keep live execution disabled. Do not change configuration defaults to live mode. Do not run live trading tests.
6. Make small, focused changes. One logical task per commit/change-set. Avoid broad refactors, formatting the whole repository, renaming unrelated APIs, or adding paid services.
7. Prefer the standard library and already-installed dependencies. Do not add a new dependency unless necessary; explain why and provide a dependency-free alternative if practical.
8. Add regression tests before or alongside each fix. Run the narrow tests first, then the broader suite. Report exactly what ran and what failed; never claim tests passed if they were skipped.
9. After each phase, summarize changed files, behavior changes, test commands/results, remaining risks, and any migration/configuration steps.
10. If a fix requires a design choice or risks changing trading behavior, stop and explain the options instead of silently choosing.

### Required workflow

- **Phase A — Recon:** inspect current code and tests; map entry, exit, risk, persistence, wallet, provider and GUI flows. Verify the findings below and mark each `confirmed`, `not reproduced`, or `already fixed` with file/line evidence.
- **Phase B — Critical correctness:** fix P0 items only. Add focused regression tests. Do not proceed if critical tests fail.
- **Phase C — Risk and data integrity:** implement P1 safety/data fixes in small batches.
- **Phase D — Reliability and security:** implement P2 hardening and observability.
- **Phase E — Paper validation:** run simulations and failure-injection tests; no real transactions.
- **Phase F — Report:** produce a concise `REPAIR_REPORT.md` with findings, diffs, test results, known limitations and recommended next steps.

Do not implement every task in one enormous patch. Work phase by phase and keep each patch reviewable.

---

## 1. Critical fixes — P0

These issues can disable functionality, cause false trading signals, mishandle emergency exits, or lose position state. Verify and fix these first.

### P0.1 — `CopyWatchlist.list` shadows the built-in `list` in a type annotation

**Reported location:** `ml/ml_base/copy_trading.py`, class `CopyWatchlist`.

A method named `list()` is defined before another method uses an annotation such as `list[str]`. During class creation, the name `list` can resolve to the method rather than the built-in type, causing an import-time `TypeError: 'function' object is not subscriptable`. A broad optional-import exception in `dex_bot.py` can then silently disable copy-trading components.

**Required work:**
- Verify the current class and reproduce the import failure in a clean process.
- Prefer renaming the method to an unambiguous name such as `get_entries()` and update every caller.
- Add `from __future__ import annotations` if compatible with the project's supported Python version, but do not use it as an excuse to leave confusing shadowing in place.
- Replace broad silent optional-import handling with a logged, explicit degraded state. Do not make the entire bot fail if an optional feature is unavailable, but make the feature's disabled state visible.

**Acceptance tests:**
- Import `ml.ml_base.copy_trading` in a fresh Python process.
- Import `dex_bot` and verify copy-trading classes are available when dependencies are installed.
- Test all watchlist operations and callers after the rename.

### P0.2 — Provider outages must not permanently reject a token

**Reported locations:** `dex_bot.py`, `LiveSource._hard_verdict`, `safe_many`, `safe`, and `Engine.tick` (reported around lines 751–765; re-check current line numbers).

Transient RPC/DNS/provider failures are reportedly converted into a simple false verdict. The engine can then record a permanent rejection, mark the pool done, and remove it from the watchlist. Required RugCheck or X-verification outages may have the same effect. A provider outage is not proof that a token is unsafe.

**Required work:**
- Replace ambiguous boolean-only safety results with a structured result, e.g. `PASS`, `FAIL`, `UNKNOWN` plus `retryable`, `provider`, `reason`, `checked_at`, and `retry_after`.
- Only a definitive, valid safety failure may create a permanent rejection.
- `UNKNOWN` must remain in a retryable/watch state and must never qualify for entry while a required check is unresolved.
- Add bounded exponential backoff with jitter and a maximum retry interval; avoid hammering providers.
- Distinguish invalid responses, rate limits, timeouts, DNS errors, authentication/configuration errors, and explicit risk findings.
- Make required-provider outages visible in GUI/logs and expose which check is pending.

**Acceptance tests:**
- Simulate timeout, DNS failure, HTTP 429, malformed response, explicit unsafe verdict, and successful verdict.
- Verify transient failures do not enter the permanent rejection set and the pool is retried.
- Verify explicit unsafe verdicts are rejected.
- Verify `UNKNOWN` never permits a buy.

### P0.3 — Copy-trading must not infer buys/sells from missing or incomplete wallet data

**Reported locations:** `ml/ml_base/wallet.py`, `dex_bot.py::Engine.copy_tick()`, `ml/ml_base/copy_trading.py::detect_copy_signals()`.

Some provider adapters reportedly return a dictionary even when their calls fail or return incomplete data. Empty/missing holdings may be interpreted as sells. The in-memory `_copy_prev` baseline is lost on restart, so the first snapshot after restart may look like a set of new buys. The polling path reportedly does not persist snapshots through `tracker.record()`.

**Required work:**
- Represent each wallet capability independently: holdings, token balances, transactions/activity, native balance, and metadata. Each capability needs status (`OK`, `UNKNOWN`, `ERROR`), source, timestamp, and completeness/freshness information.
- Distinguish a confirmed empty holdings list from an unavailable holdings query.
- Persist last-known-good snapshots and baseline state before generating signals.
- On first observation or after a long gap/restart, establish a baseline without emitting buy/sell signals.
- Never infer a sale from a missing field, failed provider, stale snapshot, truncated response, or unsupported token program.
- Prefer transaction-level evidence to confirm swaps. Classify transfers, airdrops, account closure, migration, and provider omission separately from buys/sells.
- Require fresh, sufficiently complete evidence before any copy advisory or paper simulation.
- Record polling snapshots in the intended persistence layer and test restart recovery.

**Acceptance tests:**
- Provider failure with previously held tokens creates no sell signal.
- First-ever snapshot creates no buy/sell signal.
- Restart with a persisted baseline creates no duplicate buy signal.
- A confirmed transaction creates the expected signal.
- A genuine confirmed exit is distinguishable from transfer/airdrop/provider omission.
- Stale/incomplete snapshots cannot trigger copy actions.

### P0.4 — A risk halt must not stop management of already-open positions

**Reported locations:** `dex_bot.py::Engine.live_tick`, `_enforce_limits`, `_close_all_live`.

Reported behavior: `_enforce_limits()` sets `halted=True` and calls `_close_all_live()`. If a sell fails, the position remains open. Later ticks return early because the engine is halted, so the emergency close is never retried.

**Required work:**
- Separate `entries_paused` / `trading_halted` from `position_management_enabled`.
- A risk halt must block new entries but continue reconciliation, stop management, and emergency-exit retries for existing positions.
- Retry failed exits with bounded backoff and clear state/logging. Avoid uncontrolled rapid retries.
- Do not claim a position is closed until confirmed by authoritative state/balance reconciliation.
- Require an explicit, logged operator action to clear a hard halt; do not auto-resume new entries just because an API starts responding.

**Acceptance tests:**
- Trigger a hard halt with an open position.
- Make the first sell attempt fail and the next attempt succeed.
- Verify no new entries occur while the exit is retried.
- Verify the position remains tracked until confirmed closed.

### P0.5 — Persisted engine state must be crash-safe and corruption must fail closed

**Reported locations:** `dex_bot.py::Engine._save()` / `_load()` and `dex_state.json`.

Direct writes to the state file can truncate it on crash/power loss. Silently swallowing load errors can make the bot start with empty position state even though positions may exist.

**Required work:**
- Write to a temporary file in the same directory, flush and `fsync`, then atomically replace the active file with `os.replace`.
- Keep a validated previous snapshot or versioned backup with a clear retention policy.
- Add schema versioning, required-field validation, type/range checks, and migration functions.
- On corrupt/missing state when live exposure may exist, enter a recovery-required state and block new live entries. Do not silently initialize an empty live state.
- Reconcile local positions against wallet/venue state before resuming. Keep this reconciliation read-only unless explicitly authorized.
- Log persistence failures prominently; do not use broad `except: pass` around critical state.

**Acceptance tests:**
- Simulate interrupted write and verify previous state remains readable.
- Load valid old schema and test migration.
- Load truncated/corrupt state and verify recovery-required + entries blocked.
- Verify paper mode can recover safely without inventing fills or positions.

---

## 2. Risk, strategy and market-data fixes — P1

### P1.1 — Correct the DexScreener boost fallback endpoint

**Reported location:** `dex_bot.py::LiveSource.new_pools()`.

The boost endpoint reportedly returns token addresses, but the fallback joins them into a `/latest/dex/pairs/solana/...` request, which expects pair/pool addresses. Use the correct token endpoint for token addresses (for example `/tokens/v1/{chainId}/{tokenAddresses}`, respecting the provider's batch limit) or the token-pairs endpoint. Keep the pair endpoint for actual pair addresses in `LiveSource.multi()`.

**Tests:** mock boost response, verify correct URL/encoding/batch sizing, and verify one bad token does not break the entire batch. Check current provider docs before finalizing endpoint assumptions.

### P1.2 — Do not label buy transactions as unique buyers

**Reported location:** `dex_bot.py::parse_ds_pair()`.

The `m5.buys` value is reportedly a transaction count, not a count of unique wallets. Do not assign it to `buyers` if strategies interpret that as unique buyers.

**Required work:** separate `buy_tx_count`, `sell_tx_count`, and `unique_buyers`. Use `None`/unknown for unique buyers when the source does not provide it. Strategy rules requiring unique wallets must not fall back to transaction counts.

**Tests:** a pair with many buys from one wallet must not pass a unique-buyer threshold without unique-wallet evidence.

### P1.3 — Isolate paper strategy arms correctly

**Reported location:** `dex_bot.py::Engine._entries()`.

A guard reportedly returns when any position exists for a pool, while comments say paper arms run in parallel. Fixed arm ordering can then bias strategy evaluation and comparison.

**Required work:** document and implement one clear policy:
- If paper arms are intended to be independent experiments, give each arm an isolated shadow position/ledger and allow parallel evaluation.
- If only one position per pool is intended, remove misleading parallel-arm claims and ensure evaluation methodology does not imply independent results.
- Live execution must still enforce one permitted live entry per token/pool (or a clearly specified aggregate policy) and global risk limits.

**Tests:** verify deterministic arm isolation, no cross-arm state contamination, and no duplicate live exposure.

### P1.4 — Calculate true 24-hour wallet activity

**Reported location:** `ml/ml_base/wallet.py::RPCWalletSource.fetch_wallet_intel()`.

A capped `getSignaturesForAddress(limit=1000)` result length is reportedly assigned to `tx_count_24h` without filtering timestamps. This is not a true 24-hour count.

**Required work:** filter by block time within the last 24 hours, account for pagination and provider limits, and represent incomplete history explicitly. If exact count is not practical, rename the field to `recent_signature_count` and do not pretend it is a 24-hour metric.

**Tests:** include signatures older than 24 hours, missing block times, pagination, and provider truncation.

### P1.5 — Include Token-2022 holdings

**Reported location:** `ml/ml_base/wallet.py::RPCWalletSource.fetch_wallet_intel()`.

The code reportedly queries only the legacy SPL Token program. Query both the legacy Token Program and Token-2022 program, merge accounts safely, and preserve per-program query status. A failed Token-2022 query must not look like a genuine empty result.

**Tests:** legacy-only, Token-2022-only, both, duplicate/malformed account, and one-program-fails cases.

### P1.6 — Replace heuristic source detection with explicit capabilities

**Reported location:** `dex_bot.py::entry_signal()`.

A heuristic such as `sells == 0 and pc_h1 == 0` reportedly identifies a special source. Missing metrics from another provider could accidentally bypass momentum or buy/sell checks.

**Required work:** carry explicit source identity and per-field capabilities in normalized market data. A strategy may run only when its required inputs are available and fresh. Missing data should make the strategy `UNAVAILABLE`/`UNKNOWN`, not relax its rules.

**Tests:** test each source with complete, missing, zero, stale, and malformed fields. Confirm that missing values never create an easier entry condition.

### P1.7 — Add a global portfolio exposure budget

Per-arm or per-pool limits are not enough if multiple tokens/arms can open simultaneously.

**Required work:** define and enforce configurable limits for:
- total open positions;
- total deployed notional (USD and/or SOL, with explicit conversion timestamp/source);
- per-token exposure;
- per-wallet/copy-trading exposure;
- correlated or same-theme exposure where classification is reliable;
- daily loss and drawdown;
- pending orders and reserved balance.

Risk multipliers must never bypass hard portfolio caps. If a price/conversion is stale or unavailable, fail closed for new entries.

**Tests:** simultaneous entry attempts, concurrent workers, conversion failure, and limit reached between signal and order submission.

### P1.8 — Include unrealized P&L in portfolio drawdown

**Reported location:** `dex_bot.py::Engine._enforce_limits()`.

Realized-only `live_net` does not represent current equity and can miss large open losses.

**Required work:** calculate mark-to-market portfolio equity using fresh, executable exit-side quotes, subtract fees and expected exit costs where possible, and include unrealized P&L in global drawdown. A stale/missing quote is `UNKNOWN`, not zero loss. Define conservative behavior when valuation is unavailable.

**Tests:** open position moves sharply against the bot; verify global drawdown trips even without a sale. Test stale quote handling.

### P1.9 — Do not cache provider errors as definitive safety failures

**Reported location:** `dex_bot.py::LiveSource._soft_check()`.

GMGN safety errors reportedly can be cached for the full safety TTL as though they were actual unsafe findings.

**Required work:** share the PASS/FAIL/UNKNOWN result model from P0.2. Cache valid positive/negative results with source timestamps; use shorter retry/backoff for transient errors; never turn a timeout into a permanent risk verdict.

**Tests:** transient error followed by success, explicit fail cached, cache expiry, and malformed response.

### P1.10 — Secure the GUI if it can bind beyond localhost

**Reported location:** `gui/app.py`.

Default loopback binding is appropriate. If the GUI binds to `0.0.0.0` or a LAN interface, state-changing endpoints reportedly lack real user authentication. A custom header is not authentication.

**Required work:**
- Keep `127.0.0.1` as the safe default.
- Refuse or prominently warn on non-loopback binding unless authentication is configured.
- If remote access is supported, require authentication, secure session/cookie settings, CSRF protection, Origin/Host validation, and TLS/VPN/reverse-proxy guidance.
- Never expose an unauthenticated control panel directly to the public internet.

**Tests:** verify loopback default, unauthenticated remote requests rejected, CSRF/Origin checks, and safe error responses.

### P1.11 — Correct copy-signal amount units

**Reported locations:** `ml/ml_base/copy_trading.py::detect_copy_signals()` and GUI `_ui_amount()`.

A token quantity (`ui_amount`) is reportedly passed into a field named `amount_usd`.

**Required work:** store `token_amount`, token decimals, mint, and optional `amount_usd` separately. Only populate USD value when a trustworthy price and timestamp exist. Unknown USD value must remain `None`, not be guessed.

**Tests:** token amount and USD valuation are distinct; decimals handled correctly; missing price yields unknown USD.

### P1.12 — Persist wallet snapshots and distinguish advisory from simulated copy fills

**Reported locations:** `Engine.copy_tick()`, `WalletTracker`, `CopyTrader.mark_copied()`.

Polling reportedly fetches without recording the snapshot. A `paper_advisory` record may also be marked `copied`, which can mislead the UI into showing an executed copy.

**Required work:** persist complete snapshots and baseline state. Use distinct statuses such as `observed`, `eligible`, `advisory_acknowledged`, `paper_simulated`, `paper_filled`, `failed`, and `skipped`. Only show a fill when a paper execution simulation actually produced one.

**Tests:** restart persistence, UI status mapping, advisory not counted as a fill, and paper fill ledger reconciliation.

---

## 3. Additional hardening recommendations — P2

Verify whether these are already covered before implementing. Avoid duplicate systems if equivalent protections exist.

### P2.1 — Market-data freshness and provenance

Every normalized pool/token/position snapshot should carry `source`, `observed_at`, `received_at`, and freshness/validity status. Do not use stale data for entries. For exits, prefer executable quotes and show stale/unknown valuation explicitly. Track provider latency and last-success time.

### P2.2 — Validate configuration at startup

Validate all numeric environment/config values for type, finiteness, allowed range, and sensible relationships. Reject NaN/Infinity, negative timeouts, impossible percentages, invalid position sizes, and contradictory risk settings. Redact secrets from validation errors. Fail startup safely rather than silently falling back to unsafe defaults.

### P2.3 — Normalize errors and remove silent critical exception handling

Use typed errors or structured outcomes for provider, persistence, parsing, execution, and risk subsystems. Broad catches may be acceptable at optional UI boundaries, but must log context and set an explicit degraded state. Never silently swallow a failed state save, failed risk check, or failed exit.

### P2.4 — Time correctness

Use UTC-aware timestamps for persisted events and provider data. Use a monotonic clock for in-process durations, retry timers, and timeouts. Avoid comparing naive and timezone-aware timestamps. Make 24-hour windows explicit.

### P2.5 — Retention and ordering correctness

Review any cleanup based on lexical sorting of IDs or timestamps. Use parsed timestamps and explicit age-based retention. Add indexes/retention policies for growing SQLite tables and ensure cleanup never deletes active positions, wallet baselines, or audit history needed for recovery.

### P2.6 — Idempotency and duplicate execution protection

Before any future live mode, define unique intent/order IDs, deduplicate retries, persist intent before submission, reconcile uncertain submissions, and ensure a timeout cannot cause a second order when the first may have succeeded. For paper mode, use the same state machine so the behavior can be tested safely.

### P2.7 — Concurrency and race conditions

Audit concurrent scanner, GUI, wallet poller, strategy, persistence, and execution tasks. Protect shared state with appropriate locks/queues/transactions. Avoid holding locks during network calls. Add tests for two simultaneous signals, duplicate ticks, and shutdown during persistence.

### P2.8 — Shutdown and restart behavior

Implement graceful shutdown: stop new entries, finish or safely cancel pending paper tasks, persist state, close DB/network sessions, and report any open positions. On restart, reconcile state before enabling entries. A restart must not duplicate copy signals or paper fills.

### P2.9 — Structured audit trail

Record why each token was accepted/rejected/held, which checks ran, source timestamps, strategy and configuration version, risk decision, simulated order intent/fill, and exit reason. Never log secrets or full private wallet material. Make the decision trace visible in GUI.

### P2.10 — Observability and health states

Expose provider health, last successful request, error rate, retry/backoff state, queue lag, scanner throughput, stale-data counts, DB/persistence health, and feature availability. Distinguish `healthy`, `degraded`, `blocked`, and `recovery_required` rather than one generic running flag.

### P2.11 — Test quality and environment reproducibility

- Ensure test discovery works from the repository root.
- Resolve duplicate test module names and import-path assumptions.
- Declare all required test/runtime dependencies, including optional chain libraries, in the correct dependency files.
- Add a documented clean-environment test command.
- Avoid tests that rely on network access or real wallets; use deterministic fixtures/mocks.
- Add a small smoke test for importing the core modules.

### P2.12 — Secret and archive hygiene

The supplied project archive reportedly contained `.env` and multiple `.env.bak.*` files. The contents were not inspected. Check whether any real credentials were present and rotate any that may have been exposed. Add/verify `.gitignore` and archive exclusions for `.env*`, wallet keypairs, private keys, database files, logs, caches, and local backups. Do not commit credentials. Never include secret values in the repair report.

---

## 4. Architecture rules that should remain true

These are invariants, not optional feature requests:

1. **Unknown is not safe.** Missing or unavailable required data cannot become a pass.
2. **Unknown is not unsafe either.** A transient outage must not become a permanent rejection.
3. **No new entry while required checks are unresolved.**
4. **Risk halt blocks entries, not position care.** Existing positions must continue to be reconciled and managed.
5. **No state loss by silent fallback.** Corrupt state requires recovery, not an empty portfolio assumption.
6. **No signal from absence alone.** A missing wallet holding is not proof of a sale.
7. **No false precision.** Transaction counts are not unique buyers; token quantity is not USD; capped signatures are not a 24-hour count.
8. **Risk caps are global and authoritative.** Strategy multipliers and copy signals cannot override them.
9. **Paper and live state are separate.** A paper fill must never be represented as a real execution.
10. **Every important decision is explainable.** Store the inputs, source, timestamp, rule, and reason.
11. **Live mode remains explicitly disabled throughout this repair.**

---

## 5. Suggested implementation order

| Order | Work | Why it comes here |
|---|---|---|
| 1 | P0.1 import failure and visible optional-feature status | Restore reliable module loading and expose disabled features |
| 2 | P0.2 PASS/FAIL/UNKNOWN provider model | Prevent outage-driven false rejections and unsafe passes |
| 3 | P0.3 wallet capability status, baseline, persistence | Prevent false copy signals and restart duplicates |
| 4 | P0.4 halt/exit management state machine | Ensure open positions remain managed after a halt |
| 5 | P0.5 atomic state persistence and recovery mode | Prevent silent loss of position state |
| 6 | P1.1–P1.6 market/wallet/strategy correctness | Fix misleading data and biased strategy evaluation |
| 7 | P1.7–P1.9 portfolio risk and safety cache | Enforce portfolio-wide protection |
| 8 | P1.10–P1.12 GUI/copy-trading correctness | Secure controls and make copy status truthful |
| 9 | P2 hardening | Improve reliability, observability and maintainability |
| 10 | Paper soak test and final audit | Validate behavior under realistic failure conditions |

Do not start a later phase while a P0 regression test is failing.

---

## 6. Required verification matrix

OpenCode should add or update tests to cover these scenarios. Use mocks/fakes; never call a live trading endpoint.

| Scenario | Expected behavior |
|---|---|
| RPC timeout / DNS failure | Required check becomes UNKNOWN; retry scheduled; no entry; no permanent rejection |
| Explicit unsafe token verdict | Definitive FAIL; rejection recorded with source/reason |
| Required provider rate-limited | UNKNOWN/degraded; no entry; bounded backoff |
| Wallet holdings endpoint fails | Holdings UNKNOWN; no inferred sells |
| First wallet snapshot | Baseline only; no copy signal |
| Restart after wallet snapshot | Baseline restored; no duplicate signals |
| Token-2022 query fails | Capability incomplete; not treated as empty holdings |
| Emergency sell fails once | New entries remain halted; exit retry continues |
| State write interrupted | Previous valid state remains recoverable |
| State file corrupt | Recovery-required; new entries blocked |
| Unique buyers unavailable | Strategy requiring unique buyers is unavailable, not passed using buy tx count |
| Market data stale | No new entry; stale status visible; exits use conservative policy |
| Global exposure cap reached | Additional entries rejected regardless of strategy multiplier |
| Unrealized loss breaches drawdown | Global risk halt triggers |
| GUI remote request without auth | Rejected |
| Paper advisory only | Not shown/countable as a paper fill |
| Concurrent duplicate signal | At most one intent/fill according to idempotency policy |
| Graceful shutdown/restart | State persisted and reconciled; no duplicate entry/copy signal |

---

## 7. Paper-only validation plan

After all critical fixes:

1. Run syntax/compile checks and import smoke tests.
2. Run focused tests for each changed subsystem.
3. Run the full test suite from a clean environment and document missing dependencies or collection problems.
4. Run deterministic simulations for normal market flow, provider outage, rate limit, stale data, wallet restart, failed exit, state corruption, and portfolio drawdown.
5. Run the bot in PAPER/DEMO mode for an extended observation period. Do not enable real signing or real swaps.
6. Compare signals against raw source evidence. Review false positives, false negatives, missed retries, duplicate signals, and simulated execution assumptions.
7. Only after paper results are stable should the user separately decide whether to design a live-mode review. This document does not authorize live trading.

### Minimum paper soak checklist

- [ ] No uncaught exceptions or silent feature-disable events.
- [ ] Provider outages produce visible degraded/unknown states and recover automatically.
- [ ] No entry occurs while required safety checks are unknown.
- [ ] Wallet baselines survive restart and do not emit phantom buys/sells.
- [ ] Every open paper position is tracked after restart.
- [ ] Risk halt blocks entries while continuing to manage open positions.
- [ ] Global exposure and drawdown limits work with unrealized P&L.
- [ ] UI differentiates scanned, eligible, rejected, held, paper-open, paper-closed, and advisory-only items.
- [ ] Copy-trading displays evidence, confidence, freshness and exact status.
- [ ] No credentials appear in logs, reports, commits, or exported archives.

---

## 8. What not to do

- Do not rewrite the entire engine or replace the strategy system just to make the code look cleaner.
- Do not add paid APIs, RPC subscriptions, AI services, or data vendors without explicit approval.
- Do not optimize for speed before correctness, idempotency, and risk controls are tested.
- Do not loosen safety filters to increase trade count.
- Do not turn missing data into zero, `False`, an empty holdings list, or a passing check unless the source explicitly confirms that value.
- Do not treat model confidence as a substitute for on-chain evidence or risk limits.
- Do not let ML automatically weaken hard risk constraints. ML may rank/score candidates, but deterministic risk controls remain authoritative.
- Do not automatically deploy a newly trained model into live execution. Validate model versions in paper/shadow mode first, with rollback and drift monitoring.
- Do not expose the GUI remotely without real authentication.
- Do not use real funds to test any of these fixes.

---

## 9. Final report format

At the end, create `REPAIR_REPORT.md` containing:

1. Repository revision/branch and date of audit.
2. Findings table: item, status (`fixed`, `already fixed`, `not reproduced`, `deferred`), files changed, evidence.
3. For each fix: root cause, behavior before/after, tests added.
4. Exact commands run and exact results, including skipped/blocked tests and missing dependencies.
5. Any configuration/schema migrations and backup instructions.
6. Remaining risks and known limitations.
7. Confirmation that no live trades, real swaps, or wallet-signing actions were performed.
8. Confirmation that secrets were not copied into the report.

**Completion definition:** All P0 items are fixed and covered by regression tests; P1 risk/data issues are either fixed or explicitly deferred with reasons; the test suite is reproducible; paper-mode failure scenarios behave as specified; live execution remains disabled.
