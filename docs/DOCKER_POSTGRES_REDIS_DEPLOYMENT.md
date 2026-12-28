# CryptoBot — Docker, databases and backup

The current `docker-compose.yml` has two services: `webui` (dashboard + bot) and `ntfy`.
**Postgres and Redis were removed from the stack**: the code does not use them. The previous
file with Postgres is in the git history (`docker-compose.old.yml`).

## 1. Where the data is

The stack uses Docker volumes: `cryptobot-data` → `/app/data`,
`cryptobot-db` → `/app/db`, `cryptobot-models` → `/app/ml/models`, and
`cryptobot-ntfy` → `/var/cache/ntfy`. Set `CRYPTBOT_DATA_VOLUME`, `CRYPTBOT_DB_VOLUME`,
`CRYPTBOT_MODELS_VOLUME` or `NTFY_DATA_VOLUME` in `.env` to use custom volume names.
Back up and migrate existing bind-mounted data before switching to these volumes.

| File | What it is |
|---|---|
| `/app/db/ml_events.sqlite3` | the ML database (SQLite), stored in `cryptobot-db` |
| `dex_memory.json`, `dex_memory.jsonl` | bot memory and trades |
| `dex_state.json`, `dex_execution.jsonl` | state and execution |
| `dex_trades.csv`, `dex_live_trades.csv` | paper and LIVE trades |
| `/app/ml/models` | ML models |

The bot uses **SQLite**. With an empty `DATABASE_URL` it connects to no Postgres.

## 2. Variables

| Variable | Status | Purpose |
|---|---|---|
| `GUI_BIND_ADDRESS` | optional | the host address for the dashboard port; default `127.0.0.1` |
| `GUI_AUTH_TOKEN` | recommended | the password of the `cryptobot` user and a Bearer token for the dashboard API |
| `GUI_ALLOWED_HOSTS` | optional | allowed dashboard hosts |
| `NTFY_BASE_URL`, `NTFY_BIND_ADDRESS` | optional | the ntfy address visible to the phone and the bind on the host |
| `NTFY_ENABLED`, `NTFY_TOPIC` | optional | defaults for a fresh deployment; a setting from the dashboard takes precedence |
| `DATABASE_URL` | **unused** | empty = SQLite. Set only deliberately (section 3) |

Keep secrets in `.env` (it is in `.gitignore`), never in the repository.

## 3. Postgres (optional, unused)

The code (`ml/ml_base/db.py`, `memory.py`) supports Postgres when `DATABASE_URL`
(or `SHARED_DATABASE_URL`) is set. This makes sense only for several
bot instances with a shared memory. With a single instance SQLite is simpler
and sufficient.

To enable it you have to add a `postgres:16-alpine` service to compose
(pattern: the old compose file from the git history), set `POSTGRES_PASSWORD` and `DATABASE_URL`
and migrate the data from SQLite separately. `ml/ml_base/db.py` calls `init_schema()`
on every `connect()`, so **never point `DATABASE_URL` at a Market Data database**.

The `/DATA/AppData/cryptobot/postgres-new` directory on the server (an empty Postgres from the
old stack) and the older `/DATA/AppData/cryptobot/postgres` are no longer
mounted. They stay on disk until you remove them by hand.

## 4. Start and stop

```bash
docker compose up -d --build    # dashboard and ntfy; the bot starts with the dashboard (GUI_AUTOSTART=1)
docker compose logs -f webui
docker compose down             # without -v; the data is on the host disk
```

Moving from the old stack: the existing `db` container will not disappear by itself. Stop it
by hand or use `docker compose up -d --remove-orphans`.

By default the dashboard is at `http://127.0.0.1:8765`. You set a LAN address through
`GUI_BIND_ADDRESS`; without `GUI_AUTH_TOKEN` anyone on the LAN/Tailscale can control the dashboard.

## 5. Backup

A backup is a copy of the files from `/DATA/AppData/cryptobot/data` with the bot stopped
(SQLite with a running write may be inconsistent). The dashboard also has its own backup
in `settings_admin/maintenance.py`. Keep copies outside the application data directory.

## 6. Rollback

1. `docker compose down` (without `-v`).
2. Restore the old `docker-compose.old.yml` from the git history as `docker-compose.yml`.
3. `docker compose up -d --build` (this also restores the `db` service and requires `POSTGRES_PASSWORD`).
