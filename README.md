# Crypto Bot

An educational memecoin bot for Solana. It scans new pools, filters out suspicious tokens and
tests four strategies **on paper**, then reports which of them actually makes money.

> **This is not a money machine.** Memecoins can lose all their value within minutes,
> and no filter protects your capital. The default `quote` mode spends no real money;
> new LIVE entries are additionally blocked in code.

## Quick start

All you need is Docker with Compose v2. No wallet and no API keys required.

```bash
git clone <repository-url> crypto-bot
cd crypto-bot
cp .env.example .env      # optional: GUI_AUTH_TOKEN and API keys
docker compose up -d --build
```

Dashboard: <http://127.0.0.1:8765>. The bot starts together with it and its logs are in the "Logs" view.

```bash
docker compose down       # stop; data stays on disk
```

Data is stored in `/DATA/AppData/cryptobot/` (for a different disk layout, edit the `volumes:`
section in `docker-compose.yml`).

## How it works

```text
new pools → filters (liquidity, age, sells) → safety (mint, RugCheck, Jupiter)
          → 4 strategies → exit (stop / target / trailing / time / liquidity) → report and memory
```

It also ships with a web dashboard, ntfy notifications, paper copy trading, an optional AI advisor
and ML analytics.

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
- Never commit `.env` or a wallet file.
- Paper results do not automatically carry over to LIVE.

## GMGN in read-only mode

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

## Micro AI in the web UI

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

### Persistent Micro AI panel on a server

The web UI uses the existing `/app/data` volume. Put the export in
`/DATA/AppData/cryptobot/data/micro/panel.json` and leave `MICRO_AI_DIR` unset.
When updating, build the image from `main`, keep the data volume and use the base
`compose.yaml` without the old `overlay.yml`. The report is replaced independently of the image.
The web UI requires a trusted network or authentication.

## License

MITNC-1.1 (MIT + No Capture), see [LICENSE](LICENSE).
