# Konfiguracja

[← wiki](README.md)

## Co wygrywa

Od najsilniejszego:

1. **Panel → „Ustawienia”** (tylko: `MIN_LIQ`, `MIN_AGE_MIN`, `SCAN_SEC`, `MAX_POSITION_USD`,
   `MAX_RISK_MULT`, `AI_MODE`, ustawienia ntfy),
2. środowisko kontenera: sekcja `environment:` w `docker-compose.yml`, potem `.env` obok niej,
3. `/app/data/.env` (zapisuje go kreator „Konfiguracja” w panelu),
4. wartości domyślne w kodzie.

Zmiany działają po restarcie bota (ustawienia ntfy od razu). Po ręcznej edycji `.env` zrestartuj
`webui` (`docker compose up -d`), bo bot dziedziczy jego środowisko.

`LIVE_MODE` ustawia `docker-compose.yml` i to ma pierwszeństwo nad `.env`.

Wszystkie zmienne z komentarzami: [`.env.example`](../../.env.example). Sekcja GMGN i progi
`SAFE_MAX_TOP10`, `SAFE_MAX_TAX_PCT`, `SAFE_MIN_LP_BURN`, `SAFE_REJECT_FLAGS` z tego pliku
nie wpływają już na filtry bota.

Zmieniaj jedną rzecz naraz, inaczej nie wiadomo, co pomogło.

## Wejścia i pozycje

| Zmienna | Domyślnie | Co robi |
|---|---|---|
| `DEMO_START_USD` | 1000 | saldo portfela demo |
| `TRADE_USD` | 10 | bazowy rozmiar pozycji papierowej |
| `MAX_RISK_MULT` | 2.0 | górny mnożnik ryzyka |
| `MAX_POSITION_USD` | 0 | limit pozycji (0 = `TRADE_USD × MAX_RISK_MULT`) |
| `MAX_ENTRY_SLIPPAGE_PCT` | 10 | najwyższy modelowany poślizg wejścia |
| `MIN_LIQ` | 15000 | minimalna płynność puli (USD) |
| `PAPER_MIN_LIQUIDITY_USD` | 0 | dodatkowy próg tylko dla papieru |
| `PAPER_TAKE_PROFIT_PCT` | 0 | nadpisuje target w papierze (0 = target ramienia) |
| `MIN_AGE_MIN` | 10 | nie wchodź w pierwsze minuty |
| `MAX_AGE_H` | 6 | przestań obserwować starsze pule |
| `MAX_WATCH` | 100 | ile pul obserwować |
| `MAX_OPEN_PER_ARM` | 10 | otwartych pozycji na ramię |
| `PAPER_ADAPTIVE_MODE` | true | automatyczny wybór ramion |
| `PAPER_ADAPTIVE_ALLOCATION` | true | podział kapitału między ramiona |
| `PAPER_ADAPTIVE_WAIT` | true | pozwól wstrzymać wejścia |

## Czasy (sekundy)

| Zmienna | Domyślnie |
|---|---|
| `SCAN_SEC` | 150 |
| `TICK_SEC` | 30 |
| `POSITION_TICK_SEC` | 2 (0 = wyłączone) |
| `LIVE_TICK_SEC` | 5 |
| `REPORT_SEC` | 600 |
| `OBSERVER_TICK_SEC` | 60 |
| `COPY_TICK_SEC` | 60 |

## Dostawcy danych

| Zmienna | Co robi |
|---|---|
| `JUPITER_API_KEY`, `JUPITER_RPS` | lepsze limity wycen |
| `SOLANA_RPC`, `SOLANA_RPC_FALLBACKS`, `RPC_FAILOVER_ENABLED` | RPC i zapasowe endpointy |
| `DEXSCREENER_API_KEY`, `RUGCHECK_API_KEY` | wyższe limity |
| `ROUNDTRIP_MIN`, `MAX_JUPITER_IMPACT_PCT` | progi testu Jupitera |
| `X_VERIFY_REQUIRED`, `X_BEARER_TOKEN` | filtr X/Twitter |
| `DATABASE_URL`, `BOT_INSTANCE_ID` | wspólna pamięć w PostgreSQL |

## Pozostałe

- Limity i portfel LIVE: [live.md](live.md).
- AI: [ai.md](ai.md).
- Panel i ntfy: [panel.md](panel.md).
- Pamięć: `MEMORY_*` w `.env.example`.
