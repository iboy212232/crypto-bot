# ML database inventory (read-only) — input for the ML reset scopes

Source: `ml/data/ml_events.sqlite3` opened with `mode=ro` and `PRAGMA query_only=1`
(nothing written). **This is a 5 MB development copy, not the ~6.3 GB production DB**
(`/app/data/ml_events.sqlite3` in compose). Row counts below are dev data; the table
list and foreign keys come from the schema and should match production, but
production was **not inspected**. PostgreSQL (`DATABASE_URL`) was not inspected either.

## Tables (38) and the reset scope they belong to

| Spec scope | Tables | Dev rows | Notes |
|---|---|---|---|
| Training / observation events | `decisions` (8), `decision_audits` (8, FK→decisions), `shadow_predictions` (0, FK→decisions), `rejections` (7491), `observation_schedules` (2692), `scan_events` (87), `scan_cycles` (93), `memory_events` (62), `strategy_signals` (24) | | Delete children before `decisions`. `scan_events` already has retention. |
| Labels / feature snapshots | `decisions.features_json`, `decision_audits.entry_json/exit_json`, `onchain_snapshots`, `wallet_snapshots`, `wallet_snapshot_changes`, `wallet_snapshot_state`, `market_regime_snapshots` | 0-8 | Features live inside `decisions`; separating labels from events needs a column-level rule (NOT VERIFIED). Wallet tables already have retention. |
| Evaluation results | `model_evaluations` | 0 | |
| Candidate / active models | `model_registry` (0) + files `candidate_*.joblib`, `classifier_*.joblib` | 0 | Registry has `promote`, `rollback_model`, `retire_model`. Files are written by `train.py` to a caller-supplied output dir; `ml/models/` does not exist here. Files are **not** in the backup set. |
| Parameter optimizer history | `strategy_manifests` (0), `learning_state` (0)? | | Mapping not confirmed in code: NOT VERIFIED. |
| Adaptive strategy history | `adaptive_profiles` (1), `adaptive_recommendations` (1), `adaptive_switches` (0), `adaptive_state` (0) | | `adaptive_state` holds kill-switch related state per `is_kill_switch_active`; do not clear blindly. |
| Memory lessons (bot learning) | `memory_lessons` (1), `memory_events`, `memory_outbox` | | Also mirrored in `dex_memory.json[l]` (outside the DB). |

## Never touched by any ML reset

- `copy_live_*` (intents, orders, execution attempts, fills, reconciliations,
  `copy_live_module_state` which holds the persistent LIVE kill switch): LIVE exposure and safety state.
- `copy_audit_events` (audit trail), `copy_watchlist` (user configuration).
- `copy_paper_*`, `copy_events`, `copy_signals`, `copy_decisions`, `copy_module_state`:
  copy-trading paper data; belongs to a separate, explicitly selected scope if ever.

## Cross-store references

- Ledger `trades.decision_id` points at ML `decisions.decision_id` (`link_confidence='exact'`).
  There is no database-level foreign key across the two files. Deleting `decisions` leaves ledger
  trades with a dangling id and makes them unusable for training joins (`training_eligible`).
  The spec's "preserved, detached or deleted" choice must be made explicitly: proposed default =
  **detached** (keep ledger rows, keep the id, report the count of orphaned links).
- Existing deletes in code: `scan_events` retention (`scan_events.py`), wallet snapshot retention
  (`wallet.py`), copy watchlist remove. No reset exists.

## Requirements the ML reset must meet (from the spec and this inventory)

1. Preview with per-table counts; apply only with typed confirmation (as PAPER reset).
2. Fresh verified backup first (`maintenance.create` already includes `ml_events.sqlite3`); model
   `.joblib` files must be added to the backup set before any model-scope reset.
3. Bot stopped (SQLite writers); delete children before parents; one transaction per scope.
4. Active model: refuse to remove the active registry row or its file without a validated rollback target.
5. Record what was removed in `maintenance_history`.
6. Idempotent: a repeat deletes nothing.

## Not verified

Production table sizes and contents; which table the parameter optimizer writes; PostgreSQL schema
parity; location of model files in the production volume; whether anything reads `memory_*` after startup.
