# Mapa projektu

Ten dokument odpowiada na pytanie: **„który plik za co odpowiada i jak dane
przepływają przez bota?”**. Jest dla osób, które chcą czytać kod lub go
rozbudowywać. Pierwsze uruchomienie opisuje [`README.md`](README.md).

## Struktura katalogów

```text
cryptobot/
├── dex_bot.py              # główny bot: skan, strategie, pozycje, pętla
├── gmgn.py                 # opcjonalne dane GMGN (smart money, KOL, rug)
├── jupiter_exec.py         # wyceny i prawdziwe swapy przez Jupitera
├── ai_advisor.py           # opcjonalny doradca AI (veto/review)
├── memory.py               # pamięć: WARN/PATTERN, EMA, szok, TTL
├── live_check.py           # preflight przed LIVE
├── execution_quality.py    # metryki jakości wykonania
├── x_verify.py             # opcjonalna weryfikacja profilu X/Twitter
├── gui/
│   └── app.py              # panel WWW (tylko biblioteka standardowa)
├── ml/
│   ├── ml_base/            # analityka, ML, SQLite, on-chain
│   ├── tests/              # testy ML
│   └── requirements-ml.txt # opcjonalne zależności ML
├── tests/                  # testy runtime (bot, safety, slippage)
├── tools/
│   └── setup.py            # kreator .env (tryb, RPC, portfel)
├── docs/
│   ├── ANALYTICS.md        # Stages 9–14, ML, on-chain
│   ├── STAGE_7_REPORT.md
│   ├── STAGE_8_REPORT.md
│   ├── reports/            # raporty etapów i audytu
│   └── superpowers/        # plany i specyfikacje wdrożeń
├── .env.example            # wszystkie zmienne środowiskowe
├── docker-compose.yml      # bot + PostgreSQL + panel
├── casaos-compose.yml      # wariant CasaOS
└── Dockerfile
```

## Przepływ danych

```text
                 ┌──────────────────────────────┐
                 │ LiveSource                   │
                 │  new_pools()  → nowe pule    │
                 │  multi()      → świeże dane  │
                 │  safe()       → bezpieczeństwo│
                 └──────────────┬───────────────┘
                                │
                                ▼
                 ┌──────────────────────────────┐
                 │ Engine                       │
                 │  scan()  → watchlista        │
                 │  tick()  → filtry + wejścia  │
                 │  _manage() → wyjścia paper   │
                 │  live_tick() → wyjścia LIVE  │
                 │  report() → raport           │
                 └──────┬───────────┬───────────┘
                        │           │
          ┌─────────────▼──┐   ┌────▼──────────────┐
          │ memory.py      │   │ ml/ml_base/store  │
          │ lekcje WARN/   │   │ decyzje, audyty,  │
          │ PATTERN        │   │ odrzucenia, wyniki│
          └────────────────┘   └───────────────────┘
                        │
                        ▼
              dex_state.json, dex_trades.csv,
              dex_live_trades.csv, dex_memory.jsonl
```

## Najważniejsze pliki

### `dex_bot.py`

Serce projektu. Zawiera:

- konfigurację z `.env` (na górze pliku),
- `entry_signal()` i `ARMS` — logikę czterech strategii,
- `LiveSource` — pobieranie pul i filtry bezpieczeństwa,
- `Engine` — stan, pozycje, wejścia/wyjścia, raporty,
- `main()` — pętlę główną.

Kolejność pętli głównej:

1. `scan()` — nowe pule trafiają do `self.watch`,
2. `tick()` — odświeżenie danych, filtry, zarządzanie papierem, wejścia,
3. `live_tick()` — szybkie wyjścia z prawdziwych pozycji (także po halcie),
4. `report()` — raport co `REPORT_SEC`,
5. obserwator odrzuceń — pasywnie sprawdza odrzucone tokeny w tle.

### `LiveSource`

- `new_pools()` — GMGN (jeśli jest klucz) → GeckoTerminal → DexScreener,
- `multi()` — dane wielu pul naraz; fallback DexScreener, backoff przy 429,
- `prefetch()` / `safe_many()` — batch RPC + RugCheck + opcjonalnie GMGN,
- cache: twarde cechy mintu na zawsze, RugCheck/GMGN z TTL.

### `Engine`

- `self.pos` — otwarte pozycje (klucz `pool|arm`),
- `self.watch` — obserwowane pule,
- `self.done` — zakończone pule/ramiona i odrzucenia,
- `self.trades` — historia papierowa,
- `_risk_mult()` — dynamiczny mnożnik ryzyka,
- `_entries()` — otwieranie pozycji,
- `_manage()` / `_manage_live()` — wyjścia,
- `_live_risk_ok()` — bramka nowych realnych wejść (limity LIVE),
- `_enforce_limits()` / `_hard_limit_breached()` — kill switch LIVE,
- `_arm_stats()` — wspólne statystyki ramienia dla `champion()` i `report()`,
- `reconcile()` — uzgadnianie stanu z rzeczywistym portfelem po restarcie.

### `memory.py`

Uczy się na zamkniętych transakcjach:

- `bucket()` — grupuje warunki wejścia,
- `check()` — blokuje podobne straty (WARN),
- `pattern()` — wzmacnia dobre układy (PATTERN),
- EMA, szok (`MEMORY_SHOCK_PCT`), TTL i scalanie lekcji.

### `ml/ml_base/`

Warstwa analityczna i badawcza. **Nie autoryzuje transakcji.** Najważniejsze:

| Plik | Rola |
|---|---|
| `store.py` | SQLite: decyzje, audyty, odrzucenia, etykiety wyników |
| `features.py` | cechy liczbowe z danych puli |
| `market_regime.py` | reżim rynku (bull/bear/sideways/volatility) |
| `rejection_observer.py` | obserwacja odrzuconych tokenów po czasie |
| `autopsy.py` | analiza po fakcie |
| `shadow.py` | predykcje „na boku” |
| `onchain.py`, `wallet.py`, `copy_trading.py`, `kol.py` | Stages 9–12 |
| `fees.py`, `token_risk.py` | Stages 13–14 |
| `train.py`, `predict.py`, `evaluation.py` | trening i ocena modeli |
| `adaptive_strategy.py` | ranking ramion dla PAPER |

Szczegóły: [`docs/ANALYTICS.md`](docs/ANALYTICS.md).

### `gui/app.py`

Panel tylko do odczytu plików bota + Start/Stop. Nie handluje i nie zmienia
logiki strategii. Endpointy: `/api/state`, `/api/watchlist`, `/api/setup`,
`/api/start`, `/api/stop`. Wymaga nagłówka `X-GUI: 1` dla operacji zapisu.

### `jupiter_exec.py`

- `quote()` — wycena,
- `check_entry()` — wykonalność wejścia i round-trip,
- `swap()` — prawdziwa transakcja,
- `sol_balance()` / `token_balance()` — salda.

W trybie `off`/`quote` nie podpisuje transakcji.

## Pliki stanu i logów

| Plik | Znaczenie |
|---|---|
| `dex_state.json` | otwarte pozycje, `done`, limity strat, dzień |
| `dex_trades.csv` | wyniki papierowe |
| `dex_live_trades.csv` | wyniki LIVE (jedyne źródło prawdy o realnych) |
| `dex_memory.json` | pamięć lekcji |
| `dex_memory.jsonl` | surowe zdarzenia pamięci |
| `dex_execution.jsonl` | audyt wycen/wykonania LIVE |
| `ai_audit.jsonl`, `ai_review.md` | audyt doradcy AI |
| `ml/data/` | dane i modele ML (opcjonalne) |

Wszystkie pliki stanu są w `.gitignore`. Nie commituj `.env` ani portfela.

## Gdzie co zmienić

| Chcę zmienić... | Plik |
|---|---|
| progi wejścia / strategie | `ARMS`, `entry_signal`, `cheap_ok` w `dex_bot.py` |
| filtry bezpieczeństwa | `LiveSource._hard_verdict`, `_rugcheck`, `_soft_check` |
| rozmiar pozycji / ryzyko | `_risk_mult`, `TRADE_USD`, `TRADE_SOL`, `.env` |
| wyjścia | `_manage`, `_manage_live` w `dex_bot.py` |
| pamięć / lekcje | `memory.py` |
| panel WWW | `gui/app.py` |
| analitykę / ML | `ml/ml_base/` |
| dokumentację startową | `README.md` |

## Zasady, których lepiej nie łamać

1. **Domyślnie papier.** LIVE tylko po świadomej konfiguracji.
2. **Brak danych = odrzucenie** w filtrach bezpieczeństwa (fail-closed).
3. **Analityka nie autoryzuje transakcji.** Nie podłączaj ML do ścieżki
   wejścia bez testów i zrozumienia ryzyka.
4. **Nie ponawiaj `POST /execute`** — ponowienie może wysłać transakcję dwa razy.
5. **Stan LIVE to `dex_live_trades.csv` + `dex_state.json`.** Papier i LIVE
   nie mogą się mieszać.
6. **Nie wystawiaj GUI publicznie** — panel może uruchomić bota.

## Testy

```bash
# runtime
PYTHONPATH=. python -m unittest discover -s tests

# ML (opcjonalnie)
pip install -r ml/requirements-ml.txt
PYTHONPATH=. python -m unittest discover -s ml/tests
```

Na Windows PowerShell ustaw najpierw `$env:PYTHONPATH="."`.

## Dalsza lektura

- [`README.md`](README.md) — start od zera,
- [`LIVE.md`](LIVE.md) — prawdziwe środki,
- [`docs/ANALYTICS.md`](docs/ANALYTICS.md) — ML i on-chain,
- [`ml/README.md`](ml/README.md) — pakiet ML,
- [`docs/reports/`](docs/reports/) — raporty audytu i etapów.
