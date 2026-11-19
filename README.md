# cryptobot

Bot do memecoinów na Solanie: papier / wyceny Jupitera / prawdziwe transakcje.

## Pliki (co robi co)

- `dex_bot.py` - główny bot (skan, strategie, pozycje, raporty). Uruchom: `python dex_bot.py`
- `gmgn.py` - opcjonalne źródło danych GMGN (Smart Money, KOL, trenches). Bez klucza API używa GeckoTerminal.
- `jupiter_exec.py` - egzekucja na Jupiterze V2 (wyceny, kupno, sprzedaż, saldo).
- `ai_advisor.py` - opcjonalny doradca AI (veto/review). Działa w tle, z fallbackiem modeli i przycinaniem kontekstu.
- `memory.py` - pamięć bota: uczy się na zamkniętych transakcjach (WARN/PATTERN, TTL, scalanie, prune).
- `ml/` - opcjonalne, offline ML research: zapis cech paper-entry, etykiety po zamknięciu, chronologiczny trening kandydatów. Modele nie wpływają na handel; instrukcja: `ml/README.md`.
- `live_check.py` - preflight przed trybem LIVE. Uruchom: `python live_check.py`
- `tools/setup.py` - kreator pierwszego uruchomienia: tryb, RPC, portfel (tylko LIVE), rozmiar pozycji. Zapisuje `.env` z chmod 600.
- `gui/app.py` - lekki panel WWW (tylko biblioteka standardowa): pozycje, wyniki, pamięć, logi, Start/Stop. Uruchom: `python gui/app.py`
- `LIVE.md` - instrukcja obsługi LIVE i doradcy AI.
- `.env.example` - wszystkie zmienne środowiskowe. Skopiuj do `.env`.
- `setup.sh` - tworzy venv i kopiuje `.env.example`.

## Tryby (LIVE_MODE)

- `off` - tylko papier (domyślnie)
- `quote` - papier + prawdziwe wyceny Jupitera, bez portfela
- `live` - prawdziwe transakcje (wymaga LIVE_CONFIRM=YES i portfela)

## Start

```bash
./setup.sh                     # venv + kreator .env (tryb, RPC, portfel)
./venv/bin/python live_check.py
./venv/bin/python dex_bot.py
./venv/bin/python gui/app.py   # panel: http://127.0.0.1:8765
```

Kreator można uruchomić ponownie: `./venv/bin/python tools/setup.py`. Pyta o tryb, źródło RPC (publiczny albo własny URL) i - tylko dla LIVE - portfel (plik JSON albo klucz base58). Zapisuje `.env` z chmod 600 i robi kopię poprzedniego pliku.

## Demo / nauka bez pieniędzy

Tryb `off` (domyślny) to wirtualne konto demo: bot gra na papierze wszystkimi czterema ramionami, zapisuje transakcje i uczy się w `memory.py`. Nie potrzebuje portfela, konta ani klucza API. `DEMO_START_USD` ustawia wirtualne saldo widoczne w panelu. Tryb `quote` dokłada prawdziwe wyceny Jupitera (też bez portfela). Klucze Jupiter/GMGN są opcjonalne - poprawiają limit zapytań i jakość danych, nie są wymagane do nauki.

## Panel WWW

`gui/app.py` czyta pliki bota i pokazuje otwarte pozycje, ostatnie transakcje (papier i LIVE), pamięć oraz logi. Przyciski Start/Stop uruchamiają `dex_bot.py` jako proces potomny. Panel nie handluje i nie zmienia logiki bota.

- Domyślnie słucha tylko `127.0.0.1` - nie wystawiaj go publicznie (może startować bota).
- Port: `GUI_PORT` (domyślnie 8765), odświeżanie: `GUI_REFRESH_MS`.
- Jeśli bot działa już z terminala, panel to wykryje i nie pozwoli uruchomić drugiego procesu.
- Przycisk `Konfiguracja` zapisuje `.env` (chmod 600) i restartuje bota uruchomionego z panelu - bez terminala. Tryb live wymaga wpisania `YES` i portfela.
- Saldo demo rezerwuje kapitał natychmiast po wejściu (otwarta pozycja zmniejsza wolne środki), a otwarte pozycje są zachowywane po restarcie bota. Opłaty DEX (FEE) są wliczone w PnL.

## Dynamiczne ryzyko

- Wielkość pozycji nie jest sztywna: bot liczy mnożnik ryzyka ze zbiegu sygnałów (płynność, margines momentum/buy-flow, presja kupna, pamięć PATTERN, pewność AI). Zakres: `1.0` do `MAX_RISK_MULT` (domyślnie 2.0). Limit bezwzględny: `MAX_POSITION_USD` (0 = `TRADE_USD * MAX_RISK_MULT`).
- Więcej równoległych pozycji: `MAX_OPEN_PER_ARM` (domyślnie 10), `LIVE_MAX_OPEN` (domyślnie 2), `MAX_WATCH` (domyślnie 100).

## Źródła danych

Domyślnie GeckoTerminal. Ustaw `GMGN_API_KEY`, aby użyć GMGN (bogatsze dane: smart money, KOL, rug ratio, bundler).
Demo key (tylko testy): `gmgn_solbscbaseethmonadtron`.

## Weryfikacja bezpieczeństwa tokena

Przed wejściem bot sprawdza:
1. **Twarde cechy mintu** (batch RPC): mint/freeze authority, rozszerzenia Token-2022 (transfer fee, permanent delegate itd.).
2. **RugCheck**: raport danger (np. `Low Liquidity`, `Creator history of rugged tokens`).
3. **GMGN token/security** (opcjonalnie, gdy klucz ustawiony): honeypot, blacklist, buy/sell tax > `SAFE_MAX_TAX_PCT`, top-10 holderzy > `SAFE_MAX_TOP10`, LP spalony < `SAFE_MIN_LP_BURN`, aktywne flagi ryzyka. Sprawdzane równolegle (`SAFE_WORKERS`), wyniki w cache (`SAFE_TTL_SEC`). Przy skonfigurowanym GMGN brak raportu lub błąd odrzuca token. W trybach `quote`/`live` Jupiter dodatkowo sprawdza wykonalność wejścia i round-trip. Żadna kontrola nie gwarantuje bezpieczeństwa tokena.

## Stan i logi (gitignored)

- `dex_state.json` - stan pozycji
- `dex_trades.csv` - wyniki papierowe
- `dex_live_trades.csv` - wyniki LIVE
- `ai_audit.jsonl`, `ai_review.md` - audyt doradcy AI
- `dex_memory.json`, `dex_memory.jsonl` - pamięć (lekcje + surowe zdarzenia)
- `dex_execution.jsonl` - audyt LIVE wycen, realizacji, routera i czasu; Jito bez faktycznej kwoty wyjścia jest oznaczone jako estymata

## Pamięć i odporność

- Pamięć: kubełki warunków wejścia (ramię + płynność + wiek + m5). Po `MEMORY_MIN_SAMPLES` strat kubełek dostaje WARN i blokuje podobne wejścia; po seriach wygranych dostaje PATTERN. WARN żyje 60 dni, PATTERN 90. Lekcje scalają się przy 70% podobieństwa, a PATTERN spada poniżej 30% wygranych jest usuwany.
- Szybka adaptacja: EMA (`MEMORY_EMA_ALPHA`) waży ostatnie transakcje mocniej, więc WARN/PATTERN zapada już po `MEMORY_FAST_SAMPLES` (domyślnie 3) zamiast czekać na 8. Jedna katastrofa (`MEMORY_SHOCK_PCT`, np. rug / zawalenie płynności) daje natychmiastowy WARN na `MEMORY_SHOCK_TTL_D` dni. Gdy skuteczność EMA wróci powyżej `MEMORY_RECOVER_WIN`, blokada znika.
- Odporność: `get_json` respektuje `Retry-After`/`x-ratelimit-reset` i używa backoffu z jitterem. Doradca AI ma fallback modeli (`AI_ADVISOR_MODEL_FALLBACKS`) i przycina kontekst (`AI_MAX_INPUT_CHARS`).
