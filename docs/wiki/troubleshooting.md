# Troubleshooting

[← wiki](README.md)

## Log messages

The bot's log output is currently in Polish; the English meaning is in the second column.

| Log | Meaning |
|---|---|
| `WEJŚCIE` / `WYJŚCIE` | paper trade (entry / exit) |
| `bezpieczeństwo -> (False, ...)` | token rejected by the safety check |
| `PAMIĘĆ blokuje` | memory blocks: a similar setup produced losses |
| `[SIZING-REDUCE]` / `[SIZING-REJECT]` | position reduced or rejected |
| `[GAP]` | exit worse than the stop level |
| `[time] stage: N s` | a loop stage took at least a second |
| `[WATCHDOG]` | no progress for 180 s, with the thread stack next to it |
| `Timeout (` | one loop iteration takes over 15 min, dump of all threads |
| `429` | provider rate limit |

## The bot is stuck

Look for `[WATCHDOG]` and `Timeout (` **before** restarting, because restarting `webui` wipes the log
from the dashboard. You also get a "bot stuck" notification if ntfy is enabled. The watchdog only
reports; it does not restart the bot.

## It does not open positions

Often this is correct behaviour. Check in order:

- whether pools pass `MIN_LIQ` and `MIN_AGE_MIN` ("Scanner" view),
- whether adaptive mode is in `WAIT` (the `[adaptive]` line),
- whether the demo wallet has free funds,
- whether memory or the slippage limit is blocking,
- whether the APIs work (the `Skan ...` lines, i.e. "Scan ...").

## `429` and long pauses

Increase `SCAN_SEC` or `OBSERVER_TICK_SEC` and add API keys. When GeckoTerminal refuses, part of the
data comes from DexScreener.

## Startup

- `Set POSTGRES_PASSWORD` — set it in `.env` next to `docker-compose.yml`.
- Port 8765 in use — change the left side of the mapping in the `ports:` section.
- Empty dashboard right after start — wait a moment, then `docker compose logs webui`.

## A loss in LIVE

Stop the bot, review the LIVE history in the dashboard and `dex_state.json`. Do not restart without
analysis. The kill switch blocks new entries but does not undo losses.
