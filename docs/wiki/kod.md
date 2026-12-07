# Kod

[← wiki](README.md)

## Pliki

| Plik | Rola |
|---|---|
| `dex_bot.py` | bot: skan, filtry, strategie, pozycje, limity, pętla |
| `gui/app.py`, `gui/index.html` | panel WWW (biblioteka standardowa), uruchamia bota |
| `jupiter_exec.py` | wyceny i swapy przez Jupitera |
| `memory.py` | lekcje WARN / PATTERN |
| `ai_advisor.py` | doradca AI |
| `live_gate.py`, `live_stage.py`, `live_check.py` | blokada, etapy i preflight LIVE |
| `shadow.py` | prawdziwa wycena obok wejścia papierowego |
| `settings_admin/` | ustawienia z panelu, ntfy, kopie i reset |
| `envfile.py` | gdzie leży `.env` |
| `rpc_manager.py` | failover RPC |
| `x_verify.py` | filtr X/Twitter |
| `paper_wallet.py`, `price_trail.py`, `fx.py` | portfel demo, ślad cen, kursy |
| `trade_retention.py`, `paper_trades.py` | retencja i dawny format CSV |
| `execution_quality.py` | telemetria wykonania LIVE |
| `ml/ml_base/` | ledger (`trade_repository.py`), analityka, copy trading, ML |
| `tools/` | raporty, importy, naprawy, kreator `.env` |
| `tests/`, `ml/tests/` | testy |

## Przepływ

```text
LiveSource (new_pools, multi, quick, safe)
        │
        ▼
Engine (scan → tick → _entries → _manage / _manage_live → report)
        │
        ▼
ledger (trades.sqlite3), dex_state.json, ml_events.sqlite3
        ▲
        │ odczyt
panel (gui/app.py)
```

## Gdzie co zmienić

| Chcę zmienić | Miejsce |
|---|---|
| strategie | `ARMS`, `entry_signal` w `dex_bot.py` |
| tanie filtry | `cheap_ok` |
| bezpieczeństwo tokena | `LiveSource._hard_verdict`, `_rugcheck` |
| rozmiar pozycji | `Engine._risk_mult`, `Engine._entries` |
| wyjścia | `Engine._manage`, `Engine._manage_live` |
| ustawienia w panelu | `settings_admin.SCHEMA` |
| zdarzenia ntfy | `settings_admin/notify.py` |

Po zmianie przebuduj obraz i sprawdź ją najpierw na papierze.

## Zasady

1. Domyślnie papier.
2. Brak danych w filtrach bezpieczeństwa oznacza odrzucenie.
3. ML i analityka nie autoryzują transakcji.
4. Powiadomienia, wykres i telemetria nie mogą zatrzymać handlu.
