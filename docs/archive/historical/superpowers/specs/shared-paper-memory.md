# Shared Paper Memory Specification

## Goal

Let multiple bot instances share paper-trade outcomes and lessons in PostgreSQL, then automatically select bounded paper-only strategy profiles from validated historical results.

## Requirements

- PostgreSQL is the shared source of truth; Git is not used for runtime synchronization.
- Each bot instance writes paper decisions and completed outcomes with a stable instance ID and unique decision ID.
- Lessons are derived from shared completed paper outcomes. Keep WARN/PATTERN semantics, expiry, and shock behavior.
- Import existing `dex_trades.csv`, `dex_memory.json`, and `dex_memory.jsonl` idempotently; preserve originals.
- Preserve local SQLite for tests and offline research. Database URL selects PostgreSQL for shared operation.
- If PostgreSQL is unavailable, stop opening new paper positions and log the outage; continue managing open paper positions.
- Persist outcomes completed during an outage in a local SQLite outbox. Retry uploads after recovery; unique decision IDs make retries idempotent.
- Strategy adaptation applies only to PAPER. It must never change LIVE entries, sizing, exits, risk limits, or execution.
- Adaptation ranks existing strategy arms by market regime; it does not tune arbitrary thresholds, TP/SL, sizing, or risk limits.
- Require at least 100 completed paper outcomes across 50 distinct mints; compare chronologically and by mint against baseline.
- Do not activate a ranking unless it beats baseline on net return and has no worse maximum drawdown. Persist profile version, evidence, activation time, and rollback reason.
- Revert to baseline automatically when the active ranking underperforms baseline or its maximum drawdown becomes worse.
- Existing token-safety checks and hard limits remain authoritative.

## Out of scope

- Shared live-trade state or live strategy tuning.
- Automatically changing hard risk limits, wallet settings, or token-safety gates.
- Git-based concurrent database synchronization.
