# Crypto Bot

A Solana memecoin trading bot built for **learning and research**. It scans newly created DEX pools,
rejects suspicious tokens, and runs several strategies side by side on **paper** (simulated money)
to find out which of them actually earns after realistic costs. A real-money mode exists, but it is
off by default and locked in code.

> **This is not a money machine.** Memecoins can lose all their value within minutes and no filter
> protects your capital. The default `quote` mode spends no real money, and new LIVE entries are
> additionally blocked in code. Past paper results do not carry over to real trading.

## What it does

New tokens live for hours and have no history, so you cannot pick a strategy by backtesting one token.
Crypto Bot picks the strategy across **all** tokens instead:

1. **Scans** new pools (GeckoTerminal, DexScreener, optionally GMGN, wallet signals and a PumpPortal stream).
2. **Filters** cheaply: liquidity, age, buyers and sells (no sells is the classic honeypot sign).
3. **Checks safety:** mint and freeze authorities, Token-2022 extensions, RugCheck, and a Jupiter
   "buy and immediately sell" round-trip test.
4. **Trades on paper** with four strategies in parallel (`momentum_fast`, `momentum_slow`,
   `dip_after_pump`, `buy_flow`), using a slippage model that depends on pool liquidity.
5. **Exits** on stop loss, target, trailing stop, time limit or a liquidity collapse.
6. **Reports** every 10 minutes which strategy really earns on the latest trades. A "champion"
   appears only after enough trades and a positive average.
7. **Remembers** losing setups and blocks similar entries later.

```text
new pools -> cheap filters -> token safety -> 4 strategies -> position -> exit -> report and memory
```

The bot is not a sniper: it sees new pools every ~2.5 minutes, so part of each move has already happened.

## Modes

| Mode | What happens | Money |
|---|---|---|
| `quote` (default) | Paper trading plus real Jupiter quotes and an anti-honeypot test. No wallet needed. | none |
| `live` | Real swaps through Jupiter. Requires a wallet, `LIVE_CONFIRM=YES` and a staged rollout. | **real** |

LIVE has hard limits (daily loss, drawdown, net loss), a stage ladder, an emergency stop and a code-level
lock on new entries. See the [LIVE guide](docs/wiki/live.md) and the [rollout runbook](docs/LIVE_ROLLOUT_RUNBOOK.md).

## Features

- **Web dashboard** (no framework, one HTML file): positions, charts, trades, memory, logs, settings, wallets.
- **Shadow wallets:** next to each paper entry it records a real Jupiter quote to measure how
  optimistic the paper results are.
- **Paper copy trading** from watched wallets (Helius webhook or polling), advisory only.
- **Optional AI advisor** (any OpenAI-compatible API) that can veto entries, with a "shadow" test mode.
- **ML analytics:** on-chain and wallet data, fee and token-risk scoring, a strategy lab and tournament.
- **Notifications** through ntfy, with quiet hours and deduplication.
- **Android app** (Kotlin, runs the same Python core) with Polish and English UI.
- **Trade ledger** in SQLite with an audit trail, backups and a restore plan.

## Quick start

All you need is Docker with Compose v2. No wallet and no API keys required.

```bash
git clone https://github.com/iboy212232/crypto-bot.git
cd crypto-bot
cp .env.example .env      # optional: GUI_AUTH_TOKEN and API keys
docker compose up -d --build
```

Dashboard: <http://127.0.0.1:8765>. The bot starts together with it and its logs are in the "Logs" view.

```bash
docker compose down       # stop; data stays on disk
```

Persistent data uses Docker volumes: `cryptobot-data`, `cryptobot-db`, `cryptobot-models` and
`cryptobot-ntfy`. Override their names in `.env` with `CRYPTBOT_DATA_VOLUME`,
`CRYPTBOT_DB_VOLUME`, `CRYPTBOT_MODELS_VOLUME` and `NTFY_DATA_VOLUME`. Set `TZ`,
`NTFY_BASE_URL`, `GUI_BIND_ADDRESS` and `NTFY_BIND_ADDRESS` when running outside the default
local setup. Back up and migrate existing bind-mounted data before switching to these volumes.

Without Docker (Python 3.12):

```bash
./setup.sh                 # creates a venv and installs requirements.txt
python tools/setup.py      # first-run wizard, writes .env
python dex_bot.py          # the bot (paper)
python gui/app.py          # the dashboard
```

## Repository layout

| Path | Contents |
|---|---|
| `dex_bot.py` | the engine: scan, filters, strategies, exits, report |
| `jupiter_exec.py`, `live_gate.py`, `live_stage.py`, `live_check.py` | real-money execution, its lock, stage ladder and preflight |
| `gui/` | the dashboard (`app.py` server, `index.html` UI) |
| `ml/` | analytics and ML package (ledger, on-chain data, wallet history, training) |
| `settings_admin/` | dashboard settings, backups, notifications |
| `android/` | the Android app |
| `tools/` | CLI reports and maintenance tools |
| `tests/`, `ml/tests/` | the test suite |
| `docs/` | wiki and design documents |

## Tests

```bash
./run_tests.sh             # or: python -m pytest tests ml/tests
```

## Documentation

Full details: **[wiki](docs/wiki/README.md)**

- [How the bot works](docs/wiki/how-it-works.md)
- [Configuration](docs/wiki/configuration.md)
- [Running and administration](docs/wiki/running.md)
- [Troubleshooting](docs/wiki/troubleshooting.md)
- [LIVE (real money)](docs/wiki/live.md)

## Security

- Do not expose the dashboard to the internet. By default anyone on your LAN/VPN can control it
  without a password; set `GUI_AUTH_TOKEN` to lock it down.
- Never commit `.env` or a wallet file. Use a separate wallet with a small amount for LIVE.
- Paper results do not automatically carry over to LIVE.

## Optional integrations

### GMGN in read-only mode

In the web wizard, or on Android under **API keys**, a shared demo key is used by default.
To use your own access, enter your **API key** from [GMGN](https://gmgn.ai/ai) and save.
An empty field keeps the previous value. The switch back to demo removes your own key from the active file.
Configuration backups may contain earlier values.
Never enter a seed phrase or wallet key. Use a trusted connection to the dashboard.

In `.env`, set `GMGN_API_KEY`, or leave it empty for the demo. `GMGN_ENABLED=false` disables
GMGN connections. After editing by hand, restart the relevant process. The
`python tools/setup.py` wizard also lets you enter your own key, or `-` to go back to the demo.

Minute charts for a token address use GMGN with GeckoTerminal as a fallback source. The optional
`gmgn` scanner source in `SCAN_SOURCES` fetches 1h trends. DexScreener supplies pair metrics for the
standard filters. The default set of scan sources is unchanged. GMGN data is also available to ML
token analysis and to the [history fetcher](ml/GECKO_HISTORY.md). Every installation has its own configuration.

### Micro AI in the web UI

Open the **Micro AI** tab or the `/#micro` address. The panel shows chronological test results,
sell scenarios up to 60 s, wallet history, pairs and the candle queue status. The model scores the
behaviour of an observed wallet. It does not forecast returns and does not place orders.

On an analytics machine, with your own trusted model and the ML dependencies installed, prepare the
report in a Git-ignored directory.

```bash
python -m ml.wallet_history ml/data/wallets/history.sqlite3 --train
python -m ml.wallet_pairs
python -m ml.micro_export
```

The exporter checks every test prediction. Pass only `ml/data/wallets/analysis/panel.json`
to the web UI, in the `MICRO_AI_DIR` directory. The container can receive that directory and the
collector's SQLite file (`MICRO_AI_CANDLES`) as read-only volumes. The JSON file contains wallet
addresses, so restrict access to the dashboard. The report updates after a new export, and the
candle counter reads the database live.

#### Persistent Micro AI panel on a server

The web UI uses the `cryptobot-data` volume mounted at `/app/data`. Put the export at
`/app/data/micro/panel.json` inside the volume and leave `MICRO_AI_DIR` unset.
When updating, build the image from `main`, keep the data volume and use the base
`compose.yaml` without the old `overlay.yml`. The report is replaced independently of the image.
The web UI requires a trusted network or authentication.

## License

MITNC-1.1 (MIT + No Capture), see [LICENSE](LICENSE). It is a source-available license, not an OSI open-source one.
