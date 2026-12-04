# Settings, Notifications & Lifecycle — Phase 0 audit

Read-only audit of branch `feat/staged-live-rollout` (HEAD `b93d6ff`) against
`cryptobot-settings-notifications-lifecycle-spec.md`. No migrations, resets,
restarts, dependency installs or LIVE actions were performed. Ratings:
PASS / PARTIAL / FAIL / NOT VERIFIED.

## 0. Blocking finding (fix before any of this work)

**FAIL — LIVE sell retry deadlock** (`dex_bot.py` ~2318-2405, introduced in `74c12dd`).
Every sell attempt creates a new `exec_id` and persists a `prepared` execution.
After a `not_sent`/`onchain_failed` error the engine clears `sell_unresolved` and
allows a retry, but never resolves the old ledger record. The retry's
`prepare_execution` raises `ExecutionBlocked` (unresolved execution exists), the
code returns `None`, and the position can never be sold again. The ledger has no
evidence type for "not sent" by design, and reusing the `exec_id` conflicts when
`slippage_bps` changes. Needs a ledger-side design decision. Same shape on BUY.
Related, plausible and unconfirmed: ledger errors on LIVE close are only logged
(CSV audit trail is gone); the reconciliation path calls `sol_balance()` again and
catches only `LedgerError`. No test covers a sell retry after failure.
Do not set `LIVE_MODE=live` from this branch until fixed.

## 1. Audit findings

| # | Area | Status | Evidence |
|---|------|--------|----------|
| 1 | Ledger / repository | PASS | `ml/ml_base/trade_repository.py` `SqliteTradeRepository`; tables in `ledger_schema.py`: `position_journal`, `trades`, `trade_executions`, `ledger_outbox`, `conflicts`, `trade_corrections`, `import_batches`, `import_rejects`, `trade_link_candidates`, `ledger_meta`. Writer lock `ledger_lock.py` (`WriterLock`, file lock). |
| 2 | Ledger backup | PASS | `SqliteTradeRepository.backup(destination)` (line ~1586), online SQLite API, refuses to overwrite. No verification, retention or restore wrapper. |
| 3 | ML store backup | FAIL | `ml/ml_base/store.py`, `db.py`: no backup function. `ml_events.sqlite3` (~6.3 GB per compose) has none. PostgreSQL optional via `DATABASE_URL`; dump path not NOT VERIFIED. |
| 4 | Model registry | PARTIAL | `ml/ml_base/model_registry.py`: `register_model`, `promote` (with gates), `rollback_model`, `retire_model`. Lives in the ML DB; model files not inventoried. Import-without-promotion is plausible (register ≠ promote) but not tested. |
| 5 | Physical stores | PASS (mapped) | Ledger SQLite (`default_ledger_path()`), ML DB (`CRYPTBOT_DB_PATH=/app/data/ml_events.sqlite3`, or PostgreSQL), state JSON (`dex_state.json`), memory (`dex_memory.json[l]`), `dex_execution.jsonl`, `dex_shadow.jsonl`, paper wallet file, Redis (configured, unused). Not one DB; do not merge. |
| 6 | Configuration | PARTIAL | `.env` only (`tools/setup.py` `read_env`/`write_env`, `.bak.<ts>` copies, chmod 600). `dex_bot.py` has ~81 env reads, `gui/app.py` ~19. Defaults duplicated in bot and GUI. |
| 7 | Precedence | FAIL | Compose `environment:` overrides `.env` (pins `LIVE_MODE: "quote"`); GUI `config_get` prefers the `.env` file over `os.environ`. Panel and bot can disagree. |
| 8 | Settings API | PARTIAL | `POST /api/setup` validates some fields, writes `.env`, then stops and restarts the bot. No schema, versioning, history, hot-reload vs restart marker, or audit. |
| 9 | Auth / roles | FAIL | One shared `GUI_AUTH_TOKEN` bearer; with no token set there is no auth (warning only; default bind 127.0.0.1). No roles, no owner concept, no CSRF, no rate limits, no audit log. `tests/test_gui_auth.py` covers the token only. |
| 10 | Secrets | PARTIAL | `WALLET_PRIVATE_KEY`, `JUPITER_API_KEY`, `X_BEARER_TOKEN`, `AI_ADVISOR_KEY`, `GMGN_PRIVATE_KEY`, DB/Redis passwords live in plaintext `.env`. The spec forbids private keys in settings records, so the settings store must exclude them and only report presence. |
| 11 | Notifications | FAIL | No ntfy or other provider anywhere (grep: zero hits). Built from scratch. |
| 12 | Audit history | PARTIAL | Only `copy_audit_events` (copy trading) and ledger `conflicts`/`trade_corrections`. No settings or maintenance audit. |
| 13 | LIVE gate | PASS with drift | `live_gate.py` `live_entries_allowed()`, `LIVE_CONFIRM=YES`, `LIVE_STAGE` ladder, kill switch (`MAX_LIVE_LOSS_SOL`, `LiveKillSwitch`). Spec wording `LIVE_MODE=off` is outdated: code defaults to `quote` and maps `off`→`quote` (`dex_bot.py:139`). |
| 14 | CSV runtime | PARTIAL | LIVE panel reads moved to the ledger in `b93d6ff`. Remaining: `dex_bot.py:2962` retention on `dex_live_trades.csv` (dead), PAPER CSV tooling (`paper_trades.py`, `trade_retention.py`, `tools/import_*_csv.py`), GUI `read_csv` helper. Paper history already reads the ledger. |
| 15 | Data transfer | PARTIAL | Only `tools/import_paper_csv.py`, `tools/import_live_csv.py` (legacy import) and ML training-row export. No manifest, checksums, packaging or secret exclusion report. |
| 16 | Reset / restore tooling | FAIL | None exist beyond `prune_paper()` (archives then deletes old PAPER rows) and `tools/trade_retention.py`. |
| 17 | Tests | PARTIAL | `tests/` 390 pass / 5 fail; `ml/tests` 506 pass / 3 fail (`sklearn` missing). The 5 failures also fail on `a8cf28f` and look Windows-specific (file lock, file mode, stdin encoding, 2 prune tests); not run on Linux. Running both suites in one pytest call collides on two `test_shadow.py`. |

## 2. Existing vs target

| Target | Existing | Gap |
|--------|----------|-----|
| SettingsService | `.env` + `/api/setup` | typed schema, store, versions, audit, restart flags, roles |
| NotificationService | none | everything |
| MaintenanceService | ledger `backup()`, `prune_paper()` | ML backup, verify, retention, restore, runtime cleanup |
| Reset scopes | none | all five, preview and guards |
| Data Transfer | CSV importers | manifest, package, import dry-run |
| Roles / owner | one token | owner role, per-action permission, CSRF |
| Safety | LIVE gate, kill switch, ledger unresolved-execution checks | unresolved-LIVE guard reuses `trade_executions` statuses |

## 3. Proposed minimal architecture

- New package `settings_admin/` (no changes to trading logic):
  `schema.py` (typed keys, defaults, `restart_required`, `secret`), `store.py`
  (new `settings_*` tables in a small dedicated SQLite file, not the ledger or ML DB),
  `service.py`, `audit.py`, `permissions.py`, `notify/` (`provider.py`, `ntfy.py`,
  `queue.py`, `router.py`), `maintenance/` (`backup.py`, `reset.py`, `health.py`).
- `.env` stays the source for secrets and the startup source for the bot. The store
  holds non-secret settings; the bot reads effective values through one resolver with
  documented precedence.
- GUI: new `/api/admin/*` routes in `gui/app.py` that delegate to the services; a
  Settings & Administration view reusing the current shell.
- Reuse `SqliteTradeRepository.backup()`; add an equivalent ML DB backup (SQLite API,
  or `pg_dump` where configured) and put both behind the future Data Transfer service.

## 4. File-level plan by phase

- **P1 Settings foundation:** add `settings_admin/{schema,store,service,audit,permissions}.py`;
  extend `gui/app.py` auth to roles (owner/operator/viewer) while keeping the old token
  working as owner; tests `tests/test_settings_*.py`.
- **P2 Settings UI:** `gui/app.py` admin routes and view; reuse `config_get` through the
  resolver; mark restart-required keys.
- **P3 ntfy:** `settings_admin/notify/*`; hook points in `dex_bot.py` through a thin
  `emit(event)` call (no network in the trading path; async queue).
- **P4 Maintenance/backup:** `maintenance/backup.py` (verify with `PRAGMA integrity_check`
  + SHA-256, retention, restore plan); ML DB backup function.
- **P5 Runtime/PAPER/ML reset:** `maintenance/reset.py` with dry-run inventory; PAPER
  reset via explicit ledger methods (new, schema-aware); ML reset via explicit tables.
- **P6 Factory reset:** last, owner-only, after restore is tested on a copy.
- **P7 Data Transfer:** shared service and manifest; Settings only calls it.

## 5. Risks and migration notes

- `dex_bot.py` (3,035 lines) and `gui/app.py` (3,946 lines) are monolithic; hooks must
  be additive and small.
- Panel/bot precedence mismatch (item 7) will make settings look "saved but not applied"
  until the resolver exists.
- `/api/setup` restarts the bot on every save; hot-reload keys need a separate path.
- Single-token auth: no token means no auth; admin routes must refuse without a token
  once they can reset or restore.
- Backup of a ~6.3 GB ML DB needs free-space checks and must not block the bot.
- Sell/buy retry deadlock (section 0) interacts with the reset guard "no unresolved LIVE":
  a stuck `prepared` execution would block every reset.
- Windows-only test failures must be confirmed on Linux CI before the filesystem/lock
  behavior of reset is trusted.

## 6. Test plan status

| Spec test area | Status |
|----------------|--------|
| Settings schema, atomicity, audit, masking | NOT VERIFIED (nothing built) |
| ntfy success/failure/retry/quiet hours | NOT VERIFIED |
| Backup failure/verification blocks reset | NOT VERIFIED |
| PAPER reset cannot touch LIVE | NOT VERIFIED (ledger `mode` column makes it feasible) |
| Unresolved LIVE blocks reset | PARTIAL (`UNRESOLVED_STATUSES` and `ExecutionBlocked` exist) |
| No new runtime CSV | PARTIAL (see item 14) |
| Existing suites green | PARTIAL (5 + 3 failures, see item 17) |

## 7. Decisions needed from the owner

1. Fix the sell/buy retry deadlock first, and how: new ledger "retire unsent intent"
   operation, or a sticky `exec_id` with fixed slippage per position.
2. Settings storage location: new small SQLite file (recommended) vs `.env` only.
3. Precedence rule: store > compose env > `.env` > default, or keep compose pinned for LIVE keys.
4. Roles: owner / operator / viewer, with the existing token mapped to owner?
5. Spec wording: replace `LIVE_MODE=off` with `quote` as the safe default.
6. ML DB backup method (SQLite API vs `pg_dump`) and retention count.
7. ntfy: self-hosted or ntfy.sh, and whether topics need authentication.
8. Whether the 5 Windows-looking test failures must be green on Linux CI before Phase 1.
9. Whether to keep `tools/import_*_csv.py` and remove the dead LIVE CSV retention.

## 8. Not verified

PostgreSQL schema and runtime behavior; ML store tables and training artifacts layout;
Linux behavior of the 5 failing tests; real LIVE or quote-mode run of the changed
intent code; `tools/ledger_baseline.py` role; Docker secrets handling beyond `.env`.
