# Configuration

[← wiki](README.md)

## What wins

From strongest to weakest:

1. **Dashboard → "Settings"** (only: `MIN_LIQ`, `MIN_AGE_MIN`, `SCAN_SEC`, `MAX_POSITION_USD`,
   `MAX_RISK_MULT`, `AI_MODE`, ntfy settings),
2. the container environment: the `environment:` section of `docker-compose.yml`, then the `.env` next to it,
3. `/app/data/.env` (written by the "Configuration" wizard in the dashboard),
4. defaults in the code.

Changes take effect after a bot restart (ntfy settings immediately). After editing `.env` by hand, restart
`webui` (`docker compose up -d`), because the bot inherits its environment.

`LIVE_MODE` is set by `docker-compose.yml` and takes precedence over `.env`.

All variables with comments: [`.env.example`](../../.env.example). The GMGN section and the thresholds
`SAFE_MAX_TOP10`, `SAFE_MAX_TAX_PCT`, `SAFE_MIN_LP_BURN`, `SAFE_REJECT_FLAGS` from that file
no longer affect the bot's filters.

Change one thing at a time, otherwise you cannot tell what helped.

## Entries and positions

| Variable | Default | What it does |
|---|---|---|
| `DEMO_START_USD` | 1000 | demo wallet balance |
| `TRADE_USD` | 10 | base paper position size |
| `MAX_RISK_MULT` | 2.0 | upper risk multiplier |
| `MAX_POSITION_USD` | 0 | position limit (0 = `TRADE_USD × MAX_RISK_MULT`) |
| `MAX_ENTRY_SLIPPAGE_PCT` | 10 | highest modelled entry slippage |
| `MIN_LIQ` | 15000 | minimum pool liquidity (USD) |
| `PAPER_MIN_LIQUIDITY_USD` | 0 | extra threshold for paper only |
| `PAPER_TAKE_PROFIT_PCT` | 0 | overrides the paper target (0 = the arm's target) |
| `MIN_AGE_MIN` | 10 | do not enter in the first minutes |
| `MAX_AGE_H` | 6 | stop watching older pools |
| `MAX_WATCH` | 100 | how many pools to watch |
| `MAX_OPEN_PER_ARM` | 10 | open positions per arm |
| `PAPER_ADAPTIVE_MODE` | true | automatic arm selection |
| `PAPER_ADAPTIVE_ALLOCATION` | true | capital split between arms |
| `PAPER_ADAPTIVE_WAIT` | true | allow pausing entries |

## Timings (seconds)

| Variable | Default |
|---|---|
| `SCAN_SEC` | 150 |
| `TICK_SEC` | 30 |
| `POSITION_TICK_SEC` | 2 (0 = disabled) |
| `LIVE_TICK_SEC` | 5 |
| `REPORT_SEC` | 600 |
| `OBSERVER_TICK_SEC` | 60 |
| `COPY_TICK_SEC` | 60 |

## Data providers

| Variable | What it does |
|---|---|
| `JUPITER_API_KEY`, `JUPITER_RPS` | better quote rate limits |
| `SOLANA_RPC`, `SOLANA_RPC_FALLBACKS`, `RPC_FAILOVER_ENABLED` | RPC and fallback endpoints |
| `DEXSCREENER_API_KEY`, `RUGCHECK_API_KEY` | higher limits |
| `ROUNDTRIP_MIN`, `MAX_JUPITER_IMPACT_PCT` | Jupiter test thresholds |
| `X_VERIFY_REQUIRED`, `X_BEARER_TOKEN` | X/Twitter filter |
| `DATABASE_URL`, `BOT_INSTANCE_ID` | shared memory in PostgreSQL |

## Other

- LIVE limits and wallet: [live.md](live.md).
- AI: [ai.md](ai.md).
- Dashboard and ntfy: [dashboard.md](dashboard.md).
- Memory: `MEMORY_*` in `.env.example`.
