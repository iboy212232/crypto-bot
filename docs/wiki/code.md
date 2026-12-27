# Code

[← wiki](README.md)

## Files

| File | Role |
|---|---|
| `dex_bot.py` | the bot: scan, filters, strategies, positions, limits, loop |
| `gui/app.py`, `gui/index.html` | web dashboard (standard library), starts the bot |
| `jupiter_exec.py` | quotes and swaps via Jupiter |
| `memory.py` | WARN / PATTERN lessons |
| `ai_advisor.py` | AI advisor |
| `live_gate.py`, `live_stage.py`, `live_check.py` | LIVE lock, stages and preflight |
| `shadow.py` | real quote next to a paper entry |
| `settings_admin/` | dashboard settings, ntfy, backups and reset |
| `envfile.py` | where `.env` lives |
| `rpc_manager.py` | RPC failover |
| `x_verify.py` | X/Twitter filter |
| `paper_wallet.py`, `price_trail.py`, `fx.py` | demo wallet, price trail, exchange rates |
| `trade_retention.py`, `paper_trades.py` | retention and the old CSV format |
| `execution_quality.py` | LIVE execution telemetry |
| `ml/ml_base/` | ledger (`trade_repository.py`), analytics, copy trading, ML |
| `tools/` | reports, imports, repairs, `.env` wizard |
| `tests/`, `ml/tests/` | tests |

## Flow

```text
LiveSource (new_pools, multi, quick, safe)
        │
        ▼
Engine (scan → tick → _entries → _manage / _manage_live → report)
        │
        ▼
ledger (trades.sqlite3), dex_state.json, ml_events.sqlite3
        ▲
        │ read
dashboard (gui/app.py)
```

## Where to change what

| I want to change | Where |
|---|---|
| strategies | `ARMS`, `entry_signal` in `dex_bot.py` |
| cheap filters | `cheap_ok` |
| token safety | `LiveSource._hard_verdict`, `_rugcheck` |
| position size | `Engine._risk_mult`, `Engine._entries` |
| exits | `Engine._manage`, `Engine._manage_live` |
| dashboard settings | `settings_admin.SCHEMA` |
| ntfy events | `settings_admin/notify.py` |

After a change, rebuild the image and test it on paper first.

## Rules

1. Paper by default.
2. Missing data in the safety filters means rejection.
3. ML and analytics do not authorise trades.
4. Notifications, the chart and telemetry must not be able to stop trading.
