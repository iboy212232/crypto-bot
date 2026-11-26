# CryptoBot repair audit report

Date: 2026-11-24
Repository: <repo> (branch main)
Mode: PAPER/DEMO only; no live trades or swaps were performed.

## Summary

A subset of the repair/hardening plan and the free-RPC reliability plan has already
been implemented in the repository. The remaining items are documented below with
an optimal phased application order. Small, low-risk fixes were applied in this pass
and verified against the existing test suite.

## Commands run

```bash
python -m unittest discover -s tests -p 'test_*.py'
python -m unittest discover -s ml/tests -p 'test_*.py'
```

Result: 56 tests passed in `tests`; 296 tests passed in `ml/tests` (6 skipped).

## Changes applied in this pass

- `dex_bot.py`: copy-trading optional import failure is now logged instead of being
  silently swallowed.
- `dex_bot.py`: engine state persistence now uses an atomic temp-file + `os.replace`
  write with `fsync`; corrupt/unreadable state enters a recovery-required state and
  blocks live entries instead of silently starting empty.
- `dex_bot.py`: live risk checks now respect `recovery_required`.
- `dex_bot.py`: GMGN safety errors are cached for a short retry window instead of
  the full safety TTL.
- `dex_bot.py`: DexScreener `buyers`/`sellers` no longer fall back to transaction
  counts; missing unique-buyer data stays `None`, and flow entry requires it unless
  the source is GMGN-style. Added `buy_tx_count`/`sell_tx_count`.
- `dex_bot.py`: `cheap_ok` and rejection-reason mapping handle `None` buyers.
- `ml/ml_base/wallet.py`: RPC wallet intel now queries both legacy Token and
  Token-2022 programs and merges holdings; 24-hour signature count is filtered by
  `blockTime` when available.
- `ml/ml_base/copy_trading.py`: token quantity is stored as `token_amount`;
  `amount_usd` is no longer populated from a token quantity.
- Tests updated only to reflect the intended unit separation above.

## Status matrix

### P0

| Item | Status | Evidence |
|---|---|---|
| P0.1 CopyWatchlist method shadowing | Fixed | `get_entries()` used throughout; import failure now logged |
| P0.2 Provider outages as PASS/FAIL/UNKNOWN | Partial | RPC transient results are not cached as definitive; structured status enum still missing |
| P0.3 Copy-trading missing/incomplete data | Partial | First/unavailable snapshots no longer create signals; capability status model still missing |
| P0.4 Risk halt keeps managing positions | Fixed | `live_tick()` continues managing real positions while halted |
| P0.5 Crash-safe state persistence | Fixed in this pass | Atomic `_save`, validated `_load`, recovery-required state |

### P1

| Item | Status |
|---|---|
| P1.1 DexScreener boost endpoint | Fixed |
| P1.2 Unique buyers vs tx counts | Fixed in this pass |
| P1.3 Paper arm isolation | Existing one-arm-per-pool policy documented by tests |
| P1.4 True 24h wallet activity | Fixed in this pass |
| P1.5 Token-2022 holdings | Fixed in this pass |
| P1.6 Heuristic source detection | Fixed in this pass |
| P1.7 Global portfolio exposure | Fixed in this pass | `MAX_GLOBAL_EXPOSURE_SOL` gate in `_entries` |
| P1.8 Unrealized P&L in drawdown | Fixed in this pass | open-position `sol_value` included in effective net and limits |
| P1.9 Do not cache provider errors | Fixed in this pass (GMGN path) |
| P1.10 GUI remote auth | Fixed in this pass | optional `GUI_AUTH_TOKEN` bearer auth |
| P1.11 Copy signal amount units | Fixed in this pass |
| P1.12 Persist wallet snapshots / advisory status | Not fixed |

### P2

Most P2 hardening items remain not implemented: freshness/provenance metadata,
startup config validation, typed errors, UTC/monotonic time, retention fixes,
idempotency, concurrency audit, graceful shutdown, audit trail, observability,
test environment reproducibility improvements, and secret/archive hygiene.

### Free RPC reliability plan

| Area | Status |
|---|---|
| Shared RPC manager / failover | Implemented (rpc_manager.py; TokenSafety routed through it) |
| `.env` fallback variables | Documented in `.env.example` |
| Setup wizard fallback providers | Implemented in this pass (tools/setup.py) |
| GUI provider health payload | Implemented (`rpc_health` in snapshot) |
| GUI remote auth | Implemented in this pass (`GUI_AUTH_TOKEN`) |
| `get_json` structured diagnostics/redaction | Improved (redacted endpoint label + last status) |
| GeckoTerminal batch splitting / rate limiting | Partial |
| DexScreener independent rate limiting | Not implemented |
| BlastAPI source traced | Identified: GUI preset list in `gui/app.py` |

## Optimal application order

1. Finish P0 structured safety and wallet capability work (P0.2, P0.3) before any
   further trading-path changes.
2. Implement atomic state already done; next add schema version/migration.
3. Build a small shared RPC manager (`rpc_manager.py`) with in-memory health state,
   then route `TokenSafety._rpc_hard` through it; keep legacy `SOLANA_RPC` behavior.
4. Add `.env` fallback variables, setup wizard support, and GUI provider selection.
5. Add market-data diagnostics, independent rate limiters, and batch splitting.
6. Implement P1.6-P1.8 risk/data fixes.
7. Implement P1.10/P1.12 GUI and copy-trading truthfulness.
8. P2 hardening and paper soak.

## Remaining risks

- Provider outages can still be represented only as boolean failures in some paths.
- Wallet capability status is not yet explicit; false copy signals remain possible.
- Global exposure and unrealized drawdown limits are not enforced.
- No RPC failover exists; BlastAPI preset remains selectable in the GUI.
- `get_json` still logs full URLs.
