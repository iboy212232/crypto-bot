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
- `gui/app.py` - lekki panel WWW (tylko biblioteka standardowa): pozycje, wyniki, pamięć, logi, Start/Stop, podgląd danych on-chain/portfela oraz zarządzanie listą obserwowanych publicznych adresów. Uruchom: `python gui/app.py`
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

## Docker Compose / CasaOS (testy na serwerze)

`docker-compose.yml` uruchamia osobny proces bota i PostgreSQL. Dla CasaOS
użyj `casaos-compose.yml`: pojedyncza usługa uruchamia panel, a bot startuje
dopiero po naciśnięciu Start w panelu. To pozwala panelowi poprawnie zatrzymywać
i uruchamiać bot jako swój proces potomny. Wariant CasaOS używa lokalnej bazy
SQLite (odpowiedniej dla jednej instancji) i nie wymaga `.env`.

Wariant CasaOS zapisuje dane w `/DATA/AppData/cryptobot/data`, w tym SQLite.
Panel działa pod `http://<adres-serwera>:8765`. Ogranicz dostęp zaporą do
zaufanej sieci LAN/VPN — panel nie ma własnego uwierzytelniania i nie powinien
być wystawiony bezpośrednio do internetu.

```bash
docker build -t cryptobot:latest .
docker compose -f docker-compose.yml up -d --build
docker compose logs -f bot
docker compose logs -f webui
docker compose -f docker-compose.yml down       # zachowuje dane w katalogach hosta
```

W CasaOS zbuduj oba obrazy na hoście Docker, z katalogu projektu, a następnie
zaimportuj `casaos-compose.yml`:

```bash
docker build -t cryptobot:latest .
docker build -f Dockerfile.webui -t cryptobot-webui:latest .
```

Nie uruchamiaj kilku replik procesu `bot` jako sposobu skalowania handlu:
PostgreSQL współdzieli pamięć/lekcje, ale otwarte pozycje i pliki stanu nie są
koordynowane między procesami. Może to prowadzić do zduplikowanych wejść lub
rozbieżnego zarządzania pozycjami. Najpierw wymagane jest scentralizowanie
stanu pozycji i blokad/koordynacji. Panelu WWW nie należy wystawiać publicznie.

Kreator można uruchomić ponownie: `./venv/bin/python tools/setup.py`. Pyta o tryb, źródło RPC (publiczny albo własny URL) i - tylko dla LIVE - portfel (plik JSON albo klucz base58). Zapisuje `.env` z chmod 600 i robi kopię poprzedniego pliku.

## Demo / nauka bez pieniędzy

Tryb `off` (domyślny) to wirtualne konto demo: bot gra na papierze wszystkimi czterema ramionami, zapisuje transakcje i uczy się w `memory.py`. Nie potrzebuje portfela, konta ani klucza API. `DEMO_START_USD` ustawia wirtualne saldo widoczne w panelu. Tryb `quote` dokłada prawdziwe wyceny Jupitera (też bez portfela). Klucze Jupiter/GMGN są opcjonalne - poprawiają limit zapytań i jakość danych, nie są wymagane do nauki.

## Panel WWW

`gui/app.py` czyta pliki bota i pokazuje otwarte pozycje, ostatnie transakcje (papier i LIVE), pamięć, logi oraz dostępne podsumowania on-chain i portfela. Panel pozwala też importować i usuwać publiczne adresy na watchliście. Przyciski Start/Stop uruchamiają `dex_bot.py` jako proces potomny. Panel nie handluje i nie zmienia logiki bota; import watchlisty nie uruchamia pobierania aktywności ani kopiowania transakcji.

- Domyślnie słucha tylko `127.0.0.1` - nie wystawiaj go publicznie (może startować bota).
- Port: `GUI_PORT` (domyślnie 8765), odświeżanie: `GUI_REFRESH_MS`.
- Jeśli bot działa już z terminala, panel to wykryje i nie pozwoli uruchomić drugiego procesu.
- Przycisk `Konfiguracja` zapisuje `.env` (chmod 600) i restartuje bota uruchomionego z panelu - bez terminala. Tryb live wymaga wpisania `YES` i portfela.
- Saldo demo rezerwuje kapitał natychmiast po wejściu (otwarta pozycja zmniejsza wolne środki), a otwarte pozycje są zachowywane po restarcie bota. Opłaty DEX (FEE) są wliczone w PnL.

## Dynamiczne ryzyko

- Wielkość pozycji nie jest sztywna: bot liczy mnożnik ryzyka ze zbiegu sygnałów (płynność, margines momentum/buy-flow, presja kupna, pamięć PATTERN, pewność AI). Zakres: `1.0` do `MAX_RISK_MULT` (domyślnie 2.0). Limit bezwzględny: `MAX_POSITION_USD` (0 = `TRADE_USD * MAX_RISK_MULT`).
- Twarda blokada wejścia: `MAX_ENTRY_SLIPPAGE_PCT` (domyślnie 10%). Bot odrzuca sygnał, gdy modelowany poślizg względem kwoty pozycji i płynności puli przekracza limit. Działa w PAPER, QUOTE i LIVE.
- Koncentracja i wyceny: `MAX_POOL_EXPOSURE_SOL` (domyślnie `TRADE_SOL * MAX_RISK_MULT`) ogranicza realną ekspozycję na pulę do jednej pozycji; papierowe ramiona nadal działają równolegle do porównywania strategii. W QUOTE/LIVE `MAX_JUPITER_IMPACT_PCT` (domyślnie 10%) odrzuca zbyt duży lub brakujący wpływ ceny z wyceny Jupitera.
- Więcej równoległych pozycji: `MAX_OPEN_PER_ARM` (domyślnie 10), `LIVE_MAX_OPEN` (domyślnie 2), `MAX_WATCH` (domyślnie 100).

## Źródła danych

Domyślnie GeckoTerminal. Ustaw `GMGN_API_KEY`, aby użyć GMGN (bogatsze dane: smart money, KOL, rug ratio, bundler).
Demo key (tylko testy): `gmgn_solbscbaseethmonadtron`.

## Weryfikacja bezpieczeństwa tokena

Przed wejściem bot sprawdza:
1. **Twarde cechy mintu** (batch RPC): mint/freeze authority, rozszerzenia Token-2022 (transfer fee, permanent delegate itd.).
2. **RugCheck**: raport danger (np. `Low Liquidity`, `Creator history of rugged tokens`).
3. **GMGN token/security** (opcjonalnie, gdy klucz ustawiony): honeypot, blacklist, buy/sell tax > `SAFE_MAX_TAX_PCT`, top-10 holderzy > `SAFE_MAX_TOP10`, LP spalony < `SAFE_MIN_LP_BURN`, aktywne flagi ryzyka. Sprawdzane równolegle (`SAFE_WORKERS`), wyniki w cache (`SAFE_TTL_SEC`). Przy skonfigurowanym GMGN brak raportu lub błąd odrzuca token. W trybach `quote`/`live` Jupiter dodatkowo sprawdza wykonalność wejścia i round-trip. Żadna kontrola nie gwarantuje bezpieczeństwa tokena.
4. **X/Twitter** (opcjonalny gate `X_VERIFY_REQUIRED=true`): pobiera powiązany profil z metadanych GeckoTerminal i sprawdza go przez X API (`X_BEARER_TOKEN`). Domyślnie wymaga konta starszego niż 90 dni, 100 obserwujących i 10 postów; wartości można ustawić przez `X_MIN_AGE_DAYS`, `X_MIN_FOLLOWERS` i `X_MIN_POSTS`. Brak profilu, tokena API lub odpowiedzi odrzuca wejście, gdy gate jest włączony. To heurystyka wiarygodności, nie potwierdzenie właściciela projektu ani gwarancja bezpieczeństwa.

## Stan i logi (gitignored)

- `dex_state.json` - stan pozycji
- `dex_trades.csv` - wyniki papierowe
- `dex_live_trades.csv` - wyniki LIVE
- `ai_audit.jsonl`, `ai_review.md` - audyt doradcy AI
- `dex_memory.json`, `dex_memory.jsonl` - pamięć (lekcje + surowe zdarzenia)
- `dex_execution.jsonl` - audyt LIVE wycen, realizacji, routera i czasu; Jito bez faktycznej kwoty wyjścia jest oznaczone jako estymata

## Pamięć i odporność

- Pamięć: kubełki warunków wejścia (ramię + płynność + wiek + m5). Po `MEMORY_MIN_SAMPLES` strat kubełek dostaje WARN i blokuje podobne wejścia; po seriach wygranych dostaje PATTERN. WARN żyje 60 dni, PATTERN 90. Lekcje scalają się przy 70% podobieństwa, a PATTERN spada poniżej 30% wygranych jest usuwany.
- Pamięć współdzielona: przy `DATABASE_URL` wyniki papierowe i lekcje trafiają do PostgreSQL, więc kilka instancji bota widzi te same dane. Bez `DATABASE_URL` bot używa lokalnego SQLite. `PAPER_ADAPTIVE_MODE=true` włącza automatyczny wybór ramion tylko dla PAPER; LIVE pozostaje na regułach bazowych. Brak połączenia z bazą wstrzymuje nowe wejścia papierowe, ale otwarte pozycje są nadal zarządzane.- Szybka adaptacja: EMA (`MEMORY_EMA_ALPHA`) waży ostatnie transakcje mocniej, więc WARN/PATTERN zapada już po `MEMORY_FAST_SAMPLES` (domyślnie 3) zamiast czekać na 8. Jedna katastrofa (`MEMORY_SHOCK_PCT`, np. rug / zawalenie płynności) daje natychmiastowy WARN na `MEMORY_SHOCK_TTL_D` dni. Gdy skuteczność EMA wróci powyżej `MEMORY_RECOVER_WIN`, blokada znika.
- Odporność: `get_json` respektuje `Retry-After`/`x-ratelimit-reset` i używa backoffu z jitterem. Doradca AI ma fallback modeli (`AI_ADVISOR_MODEL_FALLBACKS`) i przycina kontekst (`AI_MAX_INPUT_CHARS`).

## Analityka on-chain i obserwowane portfele (Stages 9–14)

Moduły w `ml/ml_base/` są warstwą analityczną. Są oddzielone od autoryzacji transakcji: same nie podpisują ani nie wysyłają transakcji, nie zmieniają limitów ryzyka i nie włączają trybu LIVE. Błędy dostawców danych mają kończyć się brakiem/nieznaną informacją, a nie pozornie bezpieczną wartością.

### Stage 9 — On-chain intelligence (`ml/ml_base/onchain.py`)

- Ujednolica dane o tokenach i pulach z adapterów GeckoTerminal, GMGN i RPC: market cap, FDV, holderzy, koncentracja, aktywność KOL/smart money, bundle/rug, płynność, wolumen i opłaty.
- Adaptery są testowalne offline; wspólny klient zapewnia timeout, retry, cache, rate limiting i circuit breaker.
- `OnchainIntel` normalizuje odpowiedzi dostawców; brakujące dane pozostają `None`, a wynik ma poziom confidence i listę źródeł.
- Snapshoty są dopisywane do tabeli `onchain_snapshots` w SQLite; dostępne są odczyt pojedynczego snapshotu i podsumowanie.
- Brak danych o opłacie nie jest traktowany jako opłata 0 bps. Zero oznacza wyłącznie wartość jawnie zwróconą przez dostawcę.

### Stage 10 — Wallet tracking (`ml/ml_base/wallet.py`)

- Adaptery GMGN i Solana RPC pobierają publiczne dane portfela: saldo, holdings, PnL, transakcje i etykiety, o ile dostawca je udostępnia.
- Warstwa ma timeout, retry, cache, rate limiting i circuit breaker; nie wymaga klucza prywatnego do odczytu publicznego adresu.
- Snapshoty trafiają addytywnie do tabeli `wallet_snapshots`. Nieznane pola pozostają nieznane; błędy źródeł nie są interpretowane jako zerowe saldo.
- Import adresu do watchlisty nie uruchamia sam z siebie pobierania danych. Pobieranie wymaga osobnego wywołania adaptera/trackera.

### Stage 11 — Copy-trading signals (`ml/ml_base/copy_trading.py`)

- `CopyWatchlist` przechowuje publiczne adresy, etykiety (KOL, smart money, whale), status i notatki w tabeli `copy_watchlist`.
- `detect_copy_signals(current, previous)` porównuje snapshoty i może wykryć nowe holdingi (buy), znikające holdingi (sell) lub wzrost liczby transakcji (activity/transfer).
- Sygnały są obserwacyjne i mogą być przechowywane w tabeli `copy_signals`; `CopyTrader` pozostaje wyłączony domyślnie (`DEFAULT_COPY_ENABLED = False`).
- Nie ma tu automatycznego kopiowania transakcji, podpisywania ani wysyłania zleceń. Dane sygnału nie stanowią zgody na handel.

**Operacyjne uruchomienie ( Stage 11 - advisory/paper ):**
- Bot automatycznie sprawdza obserwowane portfele co `COPY_TICK_SEC` sekund (domyślnie 60 s).
- Dla każdego adresu z `copy_watchlist` (enabled_only) pobiera aktualny snapshot z łańcucha, porównuje z poprzednim i zapisuje sygnały do tabeli `copy_signals`.
- `COPY_CONFIDENCE_MIN` (low/medium/high) określa próg dokładności dla auto-copy.
- `COPY_AUTO_COPY=YES` uruchamia papierowe auto-kopiowanie (zapis `copied=1`); domyślnie wyłączony.
- Konfiguracja: `COPY_TICK_SEC`, `COPY_CONFIDENCE_MIN`, `COPY_AUTO_COPY` w `.env`.
- Panel WWW pokazuje podsumowanie sygnałów pod `/api/state` → `copy_trading`.

### Stage 12 — KOL Tracking (`ml/ml_base/kol.py`)

- `detect_kol_signals(current, previous, watchlist)` wykorzystuje porównanie snapshotów Stage 11 i zachowuje sygnały z portfeli oznaczonych jako KOL lub smart money.
- `kol_consensus(signals)` agreguje sygnały na mint, liczy unikalne portfele kupujące/sprzedające, liczbę i wartość sygnałów, kierunek netto, poziom konsensusu oraz strength 0–1. Transfery nie wpływają na kierunek.
- Domyślne okno konsensusu wynosi 1 godzinę; poziomy medium/high wymagają odpowiednio co najmniej 2/3 różnych portfeli.
- `KOLTracker` udostępnia watch/unwatch, sprawdzenie snapshotu, konsensus, top tokens i podsumowanie. Sygnały są dopisywane do `kol_signals`.
- Wynik jest wyłącznie advisory: `can_place_trade` zawsze jest `False`.

### Stage 13 — Fee Analysis (`ml/ml_base/fees.py`)

- `analyze_fees()` wylicza szacowany koszt round-trip w bps: opłata buy + sell + dwie opłaty transferowe (jeśli znane) + szacowany slippage. Udostępnia też koszt procentowy, confidence i flagi ostrzegawcze.
- Poziomy kosztu: low, medium, high, extreme lub unknown. Brak wszystkich danych o opłatach pozostawia koszt jako `None` i ryzyko `unknown`; nie zakłada zera.
- `is_fee_acceptable()` jest wyłącznie pomocniczym/advisory gate. Nieznany koszt jest nieakceptowalny (fail-closed); funkcja nie autoryzuje transakcji.
- Analizy można zapisywać addytywnie w tabeli `fee_analyses`; `FeeAnalyzer` udostępnia fetch, odczyt i podsumowanie.

### Stage 14 — Token risk i market-cap depth (`ml/ml_base/token_risk.py`)

- `analyze_token_risk()` oblicza przejrzysty score 0–100 i flagi ryzyka na podstawie FDV względem market cap, płynności, relacji market cap/liquidity, koncentracji i liczby holderów, bundle rate, rug ratio oraz wolumenu.
- Wynik zawiera wartości źródłowe, wyliczone wskaźniki, dostępność danych, confidence, score, poziom low/medium/high/extreme/unknown i wyjaśniające flagi.
- Brak pomiarów daje `risk=unknown`, `risk_score=None`; ujemne i niepoprawne pomiary nie mogą zostać przedstawione jako bezpieczne wartości.
- `is_risk_acceptable()` odrzuca wynik nieznany. Jest wyłącznie advisory i nie zmienia limitów bota ani nie zatwierdza zleceń.
- Analizy można zapisywać addytywnie w tabeli `token_risk_scores`; `TokenRiskAnalyzer` udostępnia fetch, odczyt i podsumowanie.

## Panel WWW — obserwowane portfele

Panel w `gui/app.py` pokazuje dotychczasowe dane bota oraz sekcje Stage 9/10 i listę obserwowanych portfeli. Sekcja watchlisty umożliwia:

- wklejenie jednego lub wielu **publicznych adresów Solana** (jeden na linię lub oddzielone przecinkami);
- wybór etykiety Smart Money, KOL albo Whale;
- import do lokalnej tabeli `copy_watchlist` i usuwanie adresów z listy;
- wyświetlenie adresu, etykiety i statusu obserwowania.

Endpoint `POST /api/watchlist` wymaga nagłówka `X-GUI: 1`, ogranicza treść żądania do 64 KiB i obsługuje akcje `import` oraz `remove`. Import sprawdza wszystkie adresy przed zapisem (alfabet base58, długość 32–44 znaki); jeśli choć jeden adres jest niepoprawny, cała partia jest odrzucana. Watchlista trafia też do `/api/state` pod kluczem `watched_wallets`.

**Import tylko zapisuje adresy na lokalnej liście.** Nie pobiera automatycznie historii ani aktywności, nie kopiuje transakcji, nie przyjmuje kluczy prywatnych i nie wpływa na decyzje handlowe. Panel pozostaje narzędziem zarządzania/odczytu; nie wystawiaj go publicznie.

## Testy i weryfikacja

- Stage 12: `ml/tests/test_kol.py` — 39 testów.
- Stage 13: `ml/tests/test_fees.py` — 34 testy.
- Stage 14: `ml/tests/test_token_risk.py` — 38 testów.
- GUI watchlist: `ml/tests/test_gui.py` — 5 testów, w tym import/usuwanie, walidacja batcha, dekodowanie holdingów i renderowanie kart.
- Testy Stage 9–11: `ml/tests/test_onchain.py`, `test_wallet.py`, `test_copy_trading.py`.
- Testy runtime: `tests/test_token_safety.py`, `tests/test_execution_quality.py`, `tests/test_stage7_integration.py`.
- Testy ML uruchamiaj poleceniem `./venv/bin/python -m unittest discover -s ml/tests`; testy runtime: `PYTHONPATH=. ./venv/bin/python -m unittest tests.test_token_safety tests.test_execution_quality tests.test_stage7_integration`.
- Testy adapterów i analiz działają offline na fixture’ach; nie są dowodem rentowności ani bezpieczeństwa tokenów.
