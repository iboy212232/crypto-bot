# Running and administration

[← wiki](README.md)

## Requirements

Docker with Compose v2 (minimum 2.20, ideally 2.24+) and internet access. For `quote` mode you need
no Python, wallet or API keys.

## Installation

```bash
git clone <repository-url> crypto-bot
cd crypto-bot
cp .env.example .env      # set POSTGRES_PASSWORD
docker compose up -d --build
```

Dashboard: <http://127.0.0.1:8765>.

The stack from `docker-compose.yml`:

| Service | Role |
|---|---|
| `webui` | the dashboard; it starts the bot process itself (`GUI_AUTOSTART=1`) |
| `db` | PostgreSQL; the bot uses it only when `DATABASE_URL` is set, otherwise it runs on SQLite |
| `ntfy` | phone notification server (port 7777) |

`POSTGRES_PASSWORD` is required even when the bot does not use PostgreSQL.

## Everyday commands

```bash
docker compose up -d --build   # start, or update after a code change
docker compose ps
docker compose logs -f webui   # dashboard logs; bot logs are in the dashboard ("Logs" view)
docker compose restart webui
docker compose down            # stops everything, data stays
```

Recreating the `webui` container clears the logs shown in the dashboard (they live in memory only).

## Data

The stack stores persistent state in Docker volumes: `cryptobot-data`, `cryptobot-db`,
`cryptobot-models` and `cryptobot-ntfy`. Their names can be changed in `.env` with
`CRYPTBOT_DATA_VOLUME`, `CRYPTBOT_DB_VOLUME`, `CRYPTBOT_MODELS_VOLUME` and
`NTFY_DATA_VOLUME`. Container paths remain `/app/data`, `/app/db`, `/app/ml/models` and
`/var/cache/ntfy`. Back up and migrate existing bind-mounted data before switching to these volumes.

| File | Contents |
|---|---|
| `trades.sqlite3` | ledger: PAPER and LIVE trade history |
| `dex_state.json` | open positions, finished pools, LIVE limit counters |
| `ml_events.sqlite3` | decisions, rejections, memory, wallets, ML |
| `settings.sqlite3` | settings saved in the dashboard |
| `.env` | settings and keys saved by the dashboard wizard |
| `dex_wallet.jsonl` | deposits into the demo wallet |
| `dex_trails.jsonl` | prices of closed positions (chart) |
| `dex_shadow.jsonl` | real quotes next to paper entries |
| `ai_asks.jsonl`, `ai_verdicts.jsonl` | AI counter and verdicts |
| `dex_execution.jsonl`, `dex_live_decisions.jsonl` | LIVE audit |
| `backups/`, `archive/` | backups and archive of deleted trades |

`dex_trades.csv` and `dex_live_trades.csv` are the old format. Import into the ledger with
`tools/import_paper_csv.py` and `tools/import_live_csv.py`.

## Backups and reset

Dashboard → "Administration": an on-demand backup and a reset of paper history, ML data or dashboard
settings (always with a preview). Automatic backups: `BACKUP_EVERY_HOURS` (0 = off), directory
`BACKUP_DIR`. PostgreSQL is not backed up here; restore it by hand.

## Retention

- `TRADE_RETENTION_DAYS` (0 = delete nothing): old PAPER trades go to the archive.
- `WALLET_RETENTION_DAYS` (default 1): snapshot history of tracked wallets.

## Tests

Run them in a separate container without the data volume so the tests do not touch real files:

```bash
docker compose build webui
docker run --rm -e PYTHONPATH=. cryptobot:latest python -m unittest discover -s tests
docker run --rm -e PYTHONPATH=. cryptobot:latest python -m unittest discover -s ml/tests
```

The tests check code behaviour, not profitability.

## What not to do

- Do not run several bots on the same data directory.
- Do not expose the dashboard to the internet.
- Do not commit `.env` or a wallet file.
