# Web dashboard

[← wiki](README.md)

<http://127.0.0.1:8765>

## Views

(The dashboard UI text is currently in Polish; Polish names in brackets.)

| View | Contents |
|---|---|
| Overview (Przegląd) | open positions, chart, trades, memory |
| Scanner (Skaner) | candidates and rejection reasons |
| Wallets (Portfele) | tracked addresses |
| Copy (Kopiuj) | copy-trading signals, pause and emergency stop |
| Protection (Ochrona) | on-chain data and strategy performance |
| Logs (Logi) | the bot log |
| Settings (Ustawienia) | entries and risk, AI, ntfy, wizard, backups and reset |

At the top: Start/Stop, the "Configuration" wizard, "Administration" and the SOL/USD/EUR currency
(display only).

## Access

- Localhost only by default. For the local network, set `GUI_BIND_ADDRESS` in `.env`.
- **For now**, writes (start, stop, settings) work without a password from the LAN and Tailscale.
  Lock this with `GUI_AUTH_TOKEN`; you then log in as `cryptobot` with the token as the password.
- Scripts: `Authorization: Bearer <token>`. Every write also requires the header `X-GUI: 1`.
- `GUI_ALLOWED_HOSTS`: extra host names for token-free reading.
- Do not expose the dashboard to the internet. Behind a proxy use HTTPS and forward `Authorization`.

Other variables: `GUI_PORT`, `GUI_REFRESH_MS`.

## Chart

TradingView Lightweight Charts (Apache-2.0) lives in `gui/vendor/`, with no CDN. Candles come from
GeckoTerminal and, when it refuses, from prices recorded by the bot. To update the library, replace the
file with `dist/lightweight-charts.standalone.production.js` from the npm package and check the
`integrity` hash.

## Notifications (ntfy)

Enable it and set the topic in "Settings". On the phone: the ntfy app and the server address on
port 7777 (`NTFY_BIND_ADDRESS=0.0.0.0` to make it visible on the LAN; the server has no login).
Events: bot start, bot stuck, kill switch, failed execution, position to review, position closed,
backup error. There are also quiet hours and muting of single events.
