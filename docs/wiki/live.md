# LIVE — real money

[← wiki](README.md)

You can lose everything that is in the bot's wallet.

## The lock

New LIVE entries are **locked in code** (`live_gate.LIVE_ENTRIES_APPROVED = False`). It cannot be
changed through `.env`. `main()` also warns about a known automatic-sell bug, so existing positions
must be supervised by hand.

## Rollout order

Full description: [runbook](../LIVE_ROLLOUT_RUNBOOK.md).

1. At least a week in `quote`. The shadow report compares paper with real quotes:
   `docker compose exec webui python tools/shadow_report.py`. When more than half of the quotes are
   worse than paper, paper cannot be trusted.
2. A separate wallet with a small amount, a Jupiter key and preferably your own RPC.
3. `docker compose exec webui python live_check.py` — fix everything that is red.
4. `LIVE_MODE=live` (in `docker-compose.yml`), `LIVE_CONFIRM=YES`, `LIVE_STAGE=1`, `LIVE_ARM`.
5. Only then, deliberately, open the lock in `live_gate.py` and rebuild the image.

## Stages

`LIVE_STAGE` enables a ladder of limits in SOL (stage 1: 0.02 per position, 1 open, loss 0.05).
`.env` can only tighten the limits. After 20 clean trades the bot proposes a promotion, and you
confirm it in the dashboard. An exceeded limit or a failed sell moves you back a stage.

## Limits

| Variable | Default | What it does |
|---|---|---|
| `TRADE_SOL` | 0.05 | position size |
| `LIVE_MAX_OPEN` | 2 | open positions |
| `MAX_LIVE_LOSS_SOL` | 0.15 | total net loss |
| `MAX_DAILY_LOSS_SOL` | 0.10 | daily loss (resets at midnight) |
| `MAX_LIVE_DRAWDOWN_SOL` | 0.10 | drawdown from the peak |
| `MAX_POS_LOSS_SOL` | 0.05 | loss of a single position |
| `HARD_LIMIT_CLOSE_ALL` | true | close everything when a limit is hit |
| `LIVE_MIN_SOL` | 0.02 | fee buffer |
| `MAX_EXIT_SLIPPAGE_BPS` | 1500 | slippage ceiling when retrying a sell |
| `ORDER_SLIPPAGE_BPS` | empty | empty = automatic |
| `PRIORITY_FEE_LAMPORTS` | empty | upper limit of the priority fee per transaction (max 4000000 = 0.004 SOL); empty = Jupiter chooses |

Wallet: `SOLANA_KEYPAIR_PATH` (a JSON file, `chmod 600`) or `WALLET_PRIVATE_KEY`.

## LIVE exits

Every 5 s on the Jupiter quote: time, liquidity collapse, stop, trailing, target, hard amount stop.
A halt blocks only new entries; open positions are still watched.

## Rules that must not be broken

- After a buy error the bot does not retry the transaction (it may have landed); it checks the balance.
- `POST /execute` is never retried.
- Only tokens bought by the bot are sold.
- Paper and LIVE never mix.

## Resetting the kill switch

The counters `live_net`, `live_peak`, `day_loss`, `halted`, `halt_reasons` live in `dex_state.json`
and survive a restart. After analysing the losses, stop the bot, back up the file and zero them
(`0`, `false`, `[]`). Do not delete the rest of the file.
