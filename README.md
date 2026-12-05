# cryptobot

Bot edukacyjny do memecoinów na Solanie. Domyślnie **nie wydaje prawdziwych
pieniędzy** — gra na papierze, zapisuje wyniki i uczy się na własnych błędach.

> **To nie jest maszyna do zarabiania.** Memecoiny potrafią stracić większość
> wartości w kilka minut (rug pull, honeypot, zawalenie płynności). Bot ma
> filtry bezpieczeństwa, ale **żaden filtr nie gwarantuje zysku ani ochrony
> kapitału**. Najpierw zostaw tryb `quote` (papier), poczytaj raporty i dopiero potem
> myśl o `live`.

---

## 1. Najkrótsza droga: Docker, 5 minut

Bot działa wyłącznie w Dockerze. Nie potrzebujesz Pythona, portfela, konta ani kluczy API.
Wymagane: Docker z Compose v2 (`docker compose version`, minimum 2.20, najlepiej 2.24 lub nowszy).

```bash
git clone <adres-repozytorium> cryptobot   # albo rozpakuj archiwum z Releases
cd cryptobot
cp .env.example .env                        # w .env ustaw POSTGRES_PASSWORD
docker compose up -d --build
```

Otwórz panel: <http://127.0.0.1:8765>.

### Co powinieneś zobaczyć

```bash
docker compose logs -f webui
```

- `Skan GeckoTerminal: pobrano ... pul` — bot widzi nowe pule.
- `[momentum_fast] WEJŚCIE ...` — papierowa pozycja (bez realnych środków).
- `RAPORT | obserwowane: ... | otwarte: ... | champion: ...` — wyniki ramion.
- Panel pod `http://127.0.0.1:8765` pokazuje pozycje, transakcje, pamięć i logi.

Zatrzymanie: `docker compose down` (dane zostają na dysku hosta).

---

## 2. Co ten bot właściwie robi?

W skrócie: **skanuje nowe pule → odsiewa śmieci → testuje kilka strategii
równolegle na papierze → raportuje, która strategia faktycznie zarabia.**

```text
nowe pule (GeckoTerminal / DexScreener)
        │
        ▼
tanie filtry: płynność, wiek, sprzedaże, cena
        │
        ▼
twarde bezpieczeństwo: mint/freeze authority, Token-2022, RugCheck
        │
        ▼
4 ramiona strategii → papierowe wejścia (albo LIVE, jeśli włączysz)
  + tryb adaptacyjny PAPER (PAPER_ADAPTIVE_MODE): wybór/limit ramion i alokacja
  + copy trading PAPER (sygnały KOL/smart money, tylko symulacja)
        │
        ▼
zarządzanie wyjściem: target / stop / trailing / czas / zawalenie płynności
        │
        ▼
raport + pamięć (WARN/PATTERN) + skaner z historią odrzuceń + opcjonalna analityka ML
```

Dodatkowo: failover RPC
(Solany), weryfikacja X/Twitter (opcjonalny gate), doradca AI (veto/helper).

Bot **nie jest snajperem**. Nowe pule widzi po `SCAN_SEC` (domyślnie 150 s),
więc część ruchu już się odbyła. Szybkie jest tylko wyjście z prawdziwych
pozycji (`LIVE_TICK_SEC`, domyślnie 5 s).

### Cztery ramiona strategii

Każde ramię gra niezależnie, żeby porównać pomysły na tym samym rynku.

| Ramię | Pomysł | Target | Stop |
|---|---|---|---|
| `momentum_fast` | krótki, szybki wzrost | +10% | -10% |
| `momentum_slow` | wolniejszy wzrost w godzinę | +12% | -12% |
| `dip_after_pump` | odbicie po spadku | +8% | -10% |
| `buy_flow` | przewaga kupujących | +10% | -10% |

Wszystkie ramiona zamykają pozycję po maksymalnie 15 minutach. „Champion”
pojawia się dopiero po `MIN_N=30` transakcjach i dodatniej średniej — wtedy
LIVE może handlować tylko nim (albo ramieniem wskazanym w `LIVE_ARM`).

### Tryb adaptacyjny (tylko PAPER)

Gdy `PAPER_ADAPTIVE_MODE=true` (domyślnie), bot używa profilu adaptacyjnego
(`ml/ml_base/adaptive_strategy.py`) do wyboru aktywnych ramion i alokacji
kapitału między nimi. Może też wejść w stan `WAIT` (brak wejść), jeśli żadne
ramię nie spełnia kryteriów. Wyłączenie: `PAPER_ADAPTIVE_MODE=false` — wtedy
grają wszystkie cztery ramiona. Zmienne: `PAPER_ADAPTIVE_ALLOCATION`,
`PAPER_ADAPTIVE_WAIT`, `PAPER_ADAPTIVE_MAX_ARMS`.

### Copy trading (tylko papier / symulacja)

Bot może śledzić sygnały portfeli KOL/smart money (Stage 11) i zapisywać je
jako papierowe pozycje. **Nigdy nie wykonuje prawdziwych transakcji** — nawet
z włączonym auto-copy. Panel WWW ma widok „Copy Trading” z metrykami i
kontrolami (pauza/wznowienie, stop awaryjny, kill switch LIVE). Konfiguracja
przez zmienne `COPY_*` (zakomentowane w `.env.example`).

### Panel WWW (UI 2.0)

Panel pod `http://127.0.0.1:8765` ma widoki: Overview, Scanner (audyt
odrzuceń), Wallets (śledzone portfele), Copy Trading, Security/On-chain
(wywiad łańcuchowy + inteligencja strategii), Logs, Settings. Zapis wymaga
nagłówka `X-GUI: 1`. Z sieci wymaga też ustawienia `GUI_AUTH_TOKEN`. Po ustawieniu
tokenu zaloguj się w przeglądarce jako `cryptobot`, używając tokenu jako hasła.
Skrypty mogą wysyłać token w nagłówku `Authorization: Bearer <token>`.

Wykres pozycji (Overview) używa TradingView Lightweight Charts v5.3.0 (Apache-2.0),
trzymanej w repo w `gui/vendor/` i serwowanej przez panel pod `/vendor/lightweight-charts.js`,
więc przeglądarka nie łączy się z żadnym CDN. Świece pochodzą z GeckoTerminal (serwer panelu,
limit 8 zapytań/min), a gdy ten odmawia, z własnych cen bota. Linie TP/SL/trailing liczy
`gui/app.py:exit_levels` z `dex_bot.ARMS`; otwarta pozycja odświeża ostatnią świecę z cen bota.
Aktualizacja biblioteki: podmień plik w `gui/vendor/` na `dist/lightweight-charts.standalone.production.js`
z paczki npm i sprawdź sumę `integrity` z rejestru.

---

## 3. Tryby pracy — przeczytaj przed startem

| `LIVE_MODE` | Prawdziwe pieniądze? | Portfel? | Do czego służy |
|---|---|---|---|
| `quote` **(domyślny)** | Nie | Nie | papier z wirtualnym saldem (`DEMO_START_USD`) + prawdziwe wyceny Jupitera |
| `live` | **Tak** | **Tak** | prawdziwe transakcje; wymaga `LIVE_CONFIRM=YES` |

### Zanim włączysz `live` — checklista

- [ ] Bot działał w `quote` przez co najmniej tydzień, a raport shadow (`docker compose exec webui python tools/shadow_report.py`) nie pokazuje, że papier jest zbyt optymistyczny.
- [ ] `docker compose exec webui python live_check.py` kończy się sukcesem (kod wyjścia 0).
- [ ] Masz **osobny portfel** z kwotą, której utrata Cię nie zaboli.
- [ ] Ustawiłeś małe limity: `TRADE_SOL`, `LIVE_MAX_OPEN`,
      `MAX_LIVE_LOSS_SOL`, `MAX_DAILY_LOSS_SOL`, `MAX_POS_LOSS_SOL`.
- [ ] Panel WWW nie jest wystawiony publicznie (domyślnie tylko localhost).
- [ ] Rozumiesz, że bot może stracić całość środków na portfelu.

Pełna instrukcja LIVE: [`LIVE.md`](LIVE.md).

### Etapowe wejście w LIVE (nowość)

- **Shadow-live:** w trybie `quote` obok każdego wejścia papierowego bot zapisuje prawdziwą
  wycenę Jupitera (bez portfela) do `dex_shadow.jsonl`. Raport: `tools/shadow_report.py`
  i karta „Shadow” w panelu. Wyłączysz to przez `SHADOW_ENABLED=false`.
- **Drabina etapów (`LIVE_STAGE`):** limity w **SOL** rosną stopniowo (etap 1: 0.02 SOL
  na pozycję, 1 otwarta, strata 0.05 SOL). `.env` może limity tylko zaostrzyć. Awans bot
  tylko *sugeruje* po 20 czystych transakcjach, a potwierdzasz go w panelu; naruszenie
  limitu lub nieudana sprzedaż cofa o etap.
- **Brama wejść:** nowe wejścia LIVE nadal blokuje `live_gate.py`; zdejmujesz ją
  samodzielnie, edytując ten plik i budując obraz ponownie.
- **Waluta w panelu:** przełącznik SOL / USD / EUR (tylko podgląd, nie wpływa na decyzje).

Szczegóły: [`docs/LIVE_ROLLOUT_RUNBOOK.md`](docs/LIVE_ROLLOUT_RUNBOOK.md).

---

## 4. Instalacja (Docker)

### Wymagania

- Docker z Compose v2 (Docker Desktop na Windows/macOS albo Docker Engine na Linuksie),
- połączenie z internetem,
- opcjonalnie: klucz Jupitera (lepsze limity wycen), własny RPC Solany (stabilność).

Do trybu `quote` **nie potrzebujesz żadnego klucza API**.

### Kroki

```bash
git clone <adres-repozytorium> cryptobot
cd cryptobot
cp .env.example .env
```

W `.env` ustaw co najmniej `POSTGRES_PASSWORD` (Compose odmawia startu bez niego).
Reszta zmiennych ma sensowne domyślne wartości; pełna lista z komentarzami jest w
[`.env.example`](.env.example). Następnie:

```bash
docker compose up -d --build
```

Obraz `cryptobot:latest` buduje się lokalnie z `Dockerfile`. Kontener
`webui` uruchamia panel i automatycznie startuje proces bota. Logi bota są dostępne w panelu. `.env` nie trafia do obrazu: Compose przekazuje go kontenerom w czasie
działania.

### Gdzie są dane

Dane (stan, historia, pamięć) leżą w `/DATA/AppData/cryptobot/data` na hoście
(domyślna ścieżka CasaOS/Linux), baza PostgreSQL w `/DATA/AppData/cryptobot/postgres-new`.
Na innym układzie dysków zmień ścieżki w sekcji `volumes:` w `docker-compose.yml`.

### Zmiana ustawień

Edytuj `.env` i zrestartuj: `docker compose up -d`. **`LIVE_MODE` ustawia
`docker-compose.yml`** (domyślnie `quote`) i ma pierwszeństwo przed `.env` — przejście na
`live` wymaga świadomej edycji tego pliku (oraz `LIVE_CONFIRM=YES` w `.env`).

> `.env` zawiera sekrety. Jest w `.gitignore` i `.dockerignore` — **nigdy go nie commituj**.

---

## 5. Pierwsze uruchomienie i co dalej

### Sam bot

```bash
docker compose logs -f webui      # logi procesu panelu
docker compose restart webui        # restart
```

Tryb `quote` nie potrzebuje portfela. Bot zapisuje (w katalogu danych z sekcji 4):

- `dex_state.json` — otwarte pozycje i limity,
- `dex_trades.csv` — wyniki papierowe,
- `dex_memory.json` / `dex_memory.jsonl` — pamięć i lekcje,
- `ai_audit.jsonl` / `ai_review.md` — tylko jeśli włączysz doradcę AI.

### Panel WWW

Panel to osobny kontener `webui` (uruchamia się razem z botem).

- adres: <http://127.0.0.1:8765>,
- dostęp z sieci lokalnej przez Compose wymaga jawnego `GUI_BIND_ADDRESS` w `.env`,
- panel czyta pliki bota i pozwala go uruchomić/zatrzymać,
- widoki: Overview, Scanner, Wallets, Copy Trading, Security/On-chain, Logs, Settings,
- panel może startować bota. Udostępniaj go w zaufanej sieci lub przez proxy
  z HTTPS, które przekazuje nagłówek `Authorization`.

### Zatrzymanie i restart

- `docker compose stop webui` zatrzymuje bota (`docker compose down` — całość).
- Po restarcie otwarte pozycje są odtwarzane z `dex_state.json`.
- Po halcie nowe realne wejścia są wstrzymane, ale otwarte pozycje nadal są
  pilnowane i zamykane.
- Dzienny limit strat (`MAX_DAILY_LOSS_SOL`) zeruje się o północy. Limity netto
  i drawdown (`MAX_LIVE_LOSS_SOL`, `MAX_LIVE_DRAWDOWN_SOL`) przetrwają restart
  do świadomego resetu — patrz `LIVE.md`, sekcja 9.
- Aby zresetować demo: zatrzymaj stos (`docker compose down`), zrób kopię plików stanu
  w katalogu danych i usuń `dex_state.json` oraz `dex_trades.csv`.

---

## 6. Jak czytać logi i raport

Przykładowy raport:

```text
RAPORT | obserwowane: 20 | otwarte: 3 | champion: momentum_fast | LIVE: 0 otw., netto +0.0000 SOL
  momentum_fast   n=31 win=55% śr=+4.2% med=+1.8% najgorsza=-10%
  momentum_slow   n=28 win=46% śr=+1.1% med=-0.4% najgorsza=-12%
  dip_after_pump  n=12 win=33% śr=-3.0% med=-2.5% najgorsza=-10%
  buy_flow        brak transakcji
```

- `n` — liczba transakcji w ostatnim oknie,
- `win` — odsetek zyskownych,
- `śr` — średni wynik,
- `med` — mediana (odporna na jedną wielką wygraną),
- `najgorsza` — najgorsza transakcja,
- `champion` — ramię, które spełniło minimum i ma najlepszą średnią.

### Najważniejsze komunikaty

| Log | Znaczenie |
|---|---|
| `WEJŚCIE` / `WYJŚCIE paper-...` | transakcja papierowa |
| `BLOKADA ... poślizg` | pozycja odrzucona, bo slippage > limit |
| `PAMIĘĆ blokuje` | podobny układ wcześniej przynosił straty |
| `bezpieczeństwo -> (False, ...)` | token odrzucony przez filtr |
| `Skan ... API nie zwróciło pul` | chwilowy problem dostawcy, bot próbuje dalej |
| `GET ... 429` | rate limit; dodaj klucz API lub zwiększ `SCAN_SEC` |

---

## 7. Słownik dla początkujących

| Pojęcie | Proste wyjaśnienie |
|---|---|
| **token / mint** | konkretna moneta; `mint` to jej adres w Solanie |
| **pula (pool)** | miejsce, gdzie ludzie wymieniają dwa tokeny; ma swoją płynność |
| **płynność (liquidity)** | ile pieniędzy stoi w puli; mała płynność = duży poślizg |
| **DEX** | zdecentralizowana giełda (np. Jupiter, Raydium) |
| **slippage / poślizg** | różnica między ceną oczekiwaną a faktyczną |
| **honeypot** | token, który można kupić, ale nie można sprzedać |
| **rug pull** | twórca zabiera płynność i token traci wartość |
| **RPC** | serwer, przez który bot czyta dane z Solany |
| **paper / papier** | symulacja bez prawdziwych pieniędzy |
| **ramię (arm)** | jedna strategia wejścia/wyjścia |
| **champion** | ramię z najlepszym wynikiem, które dostaje dostęp do LIVE |
| **TP / target** | poziom realizacji zysku |
| **SL / stop** | poziom ograniczenia straty |
| **trailing** | stop podążający za ceną w górę |
| **PnL** | zysk/strata |
| **SOL** | natywna waluta Solany |
| **API key** | klucz dostępu do płatnego/limitowanego API |
| **429** | „za dużo zapytań” — rate limit dostawcy |

---

## 8. Konfiguracja bez bólu

Pełna lista jest w [`.env.example`](.env.example). Najważniejsze zmienne:

| Zmienna | Domyślnie | Co robi |
|---|---|---|
| `LIVE_MODE` | `quote` | `quote` / `live` (ustawiane w `docker-compose.yml`) |
| `DEMO_START_USD` | `1000` | wirtualne saldo w panelu |
| `TRADE_USD` | `10` | rozmiar pozycji papierowej |
| `SCAN_SEC` | `150` | co ile sekund szukać nowych pul |
| `TICK_SEC` | `30` | co ile sekund aktualizować pozycje |
| `LIVE_TICK_SEC` | `5` | co ile sekund pilnować prawdziwych pozycji |
| `OBSERVER_TICK_SEC` | `60` | co ile sekund obserwator odrzuconych tokenów |
| `REPORT_SEC` | `600` | co ile sekund raport |
| `MIN_LIQ` | `15000` | minimalna płynność puli (USD) |
| `MIN_AGE_MIN` | `10` | nie wchodź w pierwsze minuty |
| `MAX_AGE_H` | `6` | przestań obserwować po 6 h |
| `MAX_ENTRY_SLIPPAGE_PCT` | `10` | maksymalny modelowany poślizg wejścia |
| `MAX_RISK_MULT` | `2.0` | maksymalny mnożnik ryzyka |
| `MAX_POSITION_USD` | `0` | limit pozycji USD (0 = TRADE_USD * MAX_RISK_MULT) |
| `MAX_POOL_EXPOSURE_SOL` | `0.1` | max ekspozycja na jedną pulę (SOL) |
| `TRADE_SOL` | `0.05` | rozmiar pozycji LIVE |
| `LIVE_MAX_OPEN` | `2` | maksymalnie otwartych pozycji LIVE |
| `MAX_LIVE_LOSS_SOL` | `0.15` | kill switch łącznej straty |
| `MAX_DAILY_LOSS_SOL` | `0.10` | dzienny limit straty |
| `MAX_POS_LOSS_SOL` | `0.05` | limit straty na jedną pozycję |
| `MAX_LIVE_DRAWDOWN_SOL` | `0.10` | kill switch drawdownu od szczytu (SOL) |
| `HARD_LIMIT_CLOSE_ALL` | `true` | przy limicie zamknij wszystkie pozycje |
| `LIVE_MIN_SOL` | `0.02` | bufor SOL na opłaty |
| `LIVE_ARM` | — | puste = champion; albo nazwa ramienia |
| `MAX_EXIT_SLIPPAGE_BPS` | `1500` | max slippage przy ponawianiu wyjścia (bps) |
| `ORDER_SLIPPAGE_BPS` | — | puste = auto (RTSE); liczba = sztywny slippage (bps) |
| `ROUNDTRIP_MIN` | `0.92` | min zwrot round-trip (anty-honeypot) |
| `MAX_JUPITER_IMPACT_PCT` | `10` | max impact ceny Jupitera (%) |
| `JUPITER_API_KEY` | — | lepsze limity wycen (opcjonalne) |
| `JUPITER_RPS` | `1.0` | żądań/s do Jupitera |
| `SOLANA_RPC` | publiczny | stabilniejszy RPC = mniej błędów |
| `SOLANA_RPC_FALLBACKS` | — | dodatkowe endpointy (przecinki) |
| `RPC_FAILOVER_ENABLED` | `true` | failover RPC (tylko odczyt) |
| `DEXSCREENER_API_KEY` | — | wyższe limity (opcjonalne) |
| `RUGCHECK_API_KEY` | — | wyższe limity (opcjonalne) |
| `X_VERIFY_REQUIRED` | `false` | dodatkowy gate weryfikacji X/Twitter |
| `AI_MODE` | `off` | `off` / `veto` / `helper` |
| `AI_MAX_INPUT_CHARS` | `6000` | max znaków wejścia do modelu |
| `DATABASE_URL` | — | wspólna pamięć PostgreSQL (opcjonalnie) |
| `BOT_INSTANCE_ID` | — | id instancji (gdy współdzielona DB) |
| `PAPER_ADAPTIVE_MODE` | `true` | automatyczny wybór ramion (tylko PAPER) |
| `PAPER_ADAPTIVE_ALLOCATION` | `true` | alokacja kapitału między ramionami |
| `PAPER_ADAPTIVE_WAIT` | `true` | pozwól stanowi WAIT (brak wejść) |
| `TRADE_RETENTION_DAYS` | `0` | usuwaj zamknięte transakcje (paper i LIVE CSV) starsze niż N dni; `0` = nie usuwaj; kopia `.bak` przed każdym usunięciem |
| `GUI_PORT` | `8765` | port panelu WWW |
| `GUI_AUTH_TOKEN` | — | token logowania panelu, wymagany do zapisu z sieci |
| `GUI_ALLOWED_HOSTS` | — | bez tokenu: dodatkowe nazwy Host (po przecinku) dopuszczone do odczytu |
| `GUI_REFRESH_MS` | `3000` | odświeżanie panelu (ms) |

Zasada: **najpierw zmieniaj jedną rzecz, potem patrz na raport.** Zmiana
pięciu parametrów naraz uniemożliwia zrozumienie, co pomogło.

---

## 9. Bezpieczeństwo tokenów — co bot sprawdza

Przed wejściem bot wykonuje kilka niezależnych kontroli:

1. **Twarde cechy mintu** (batch RPC): mint/freeze authority oraz rozszerzenia
   Token-2022 (transfer fee, permanent delegate itd.).
2. **RugCheck**: raport zagrożeń (np. `Low Liquidity`,
   `Creator history of rugged tokens`).
3. **Jupiter** (tylko `quote`/`live`): wykonalność wejścia i round-trip.
4. **X/Twitter** (opcjonalny gate): wiek konta, obserwujący, posty.

**Żadna kontrola nie gwarantuje bezpieczeństwa.** To filtry ograniczające
ryzyko, a nie certyfikat. Token może przejść wszystkie kontrole i nadal spaść
o 100%.

---

## 10. Pamięć bota (dlaczego blokuje niektóre wejścia)

Bot zapamiętuje warunki wejścia (ramię + płynność + wiek + momentum) i wyniki.
Po serii strat podobny układ dostaje `WARN` i jest blokowany. Po seriach zysków
powstaje `PATTERN`, który może zwiększyć rozmiar pozycji.

- `MEMORY_MIN_SAMPLES=8` — ile transakcji, żeby wyciągnąć wniosek,
- `MEMORY_WARN_WIN=0.25` — próg ostrzeżenia,
- `MEMORY_SHOCK_PCT=-50` — jedna katastrofa daje natychmiastowy WARN,
- `MEMORY_*_TTL_D` — jak długo żyje lekcja.

Pamięć jest lokalna (SQLite) albo współdzielona (PostgreSQL przez
`DATABASE_URL`). Szczegóły: [`.env.example`](.env.example).

---

## 11. Testy

Testy uruchamiasz w kontenerze (bez startu bota):

```bash
docker compose run --rm --no-deps -e PYTHONPATH=. webui python -m unittest discover -s tests
docker compose run --rm --no-deps -e PYTHONPATH=. webui python -m unittest discover -s ml/tests   # ML, opcjonalnie
```

Testy nie są dowodem rentowności. Sprawdzają logikę i zachowanie kodu.

Stały schemat `dex_trades.csv` i bezpieczna migracja starego nagłówka:
[`docs/PAPER_TRADES_CSV_SCHEMA.md`](docs/PAPER_TRADES_CSV_SCHEMA.md)
(`docker compose exec webui python paper_trades.py --file /app/data/dex_trades.csv --dry-run`).

---

## 12. Docker — administracja

```bash
docker compose up -d --build     # start / aktualizacja po zmianie kodu
docker compose logs -f webui
docker compose ps
docker compose down              # dane zostają w katalogach hosta
```

Przy migracji z wersji z osobną usługą `bot` zatrzymaj i usuń jej stary kontener
przed pierwszym startem nowego `webui`. Dane pozostają w katalogach hosta.

Konfiguracja PostgreSQL + Redis, wymagane zmienne i runbook backup/restore:
[`docs/DOCKER_POSTGRES_REDIS_DEPLOYMENT.md`](docs/DOCKER_POSTGRES_REDIS_DEPLOYMENT.md).
Docker domyślnie publikuje port na `127.0.0.1`. Dostęp z LAN wymaga jawnego
ustawienia `GUI_BIND_ADDRESS` oraz `GUI_ALLOWED_HOSTS` dla odczytu bez tokenu. Jeśli przekierowanie Dockera zmienia adres
połączenia widoczny dla panelu na adres mostu, zapis wymaga `GUI_AUTH_TOKEN`
także z przeglądarki na hoście.

CasaOS: zbuduj obraz (`docker compose build`), zaimportuj `casaos-compose.yml`
i ustaw `GUI_AUTH_TOKEN` w środowisku kontenera przed pierwszym zapisem w panelu.

- panel: `http://<adres-serwera>:8765`,
- dane: `/DATA/AppData/cryptobot/data`,
- **nie wystawiaj panelu do internetu**,
- nie uruchamiaj kilku replik bota na tym samym stanie — otwarte pozycje nie
  są koordynowane między procesami.

---

## 13. Dokumentacja

| Dokument | Co zawiera |
|---|---|
| [`LIVE.md`](LIVE.md) | bezpieczne przejście na prawdziwe środki, kill switch, koszty |
| [`PROJECT_MAP.md`](PROJECT_MAP.md) | mapa plików i przepływu danych |
| [`docs/ANALYTICS.md`](docs/ANALYTICS.md) | Stages 9–14, ML i analityka on-chain |
| [`ml/README.md`](ml/README.md) | trening, predykcje, tryb shadow |
| [`docs/reports/`](docs/reports/) | raporty z etapów i audytu |
| [`.env.example`](.env.example) | wszystkie zmienne z komentarzami |

---

## 14. FAQ i typowe problemy

### „Set POSTGRES_PASSWORD” przy starcie

Ustaw `POSTGRES_PASSWORD` w `.env` (obok `docker-compose.yml`) i uruchom ponownie.

### Port 8765 zajęty

Zatrzymaj proces, który go zajmuje, albo zmień lewą część mapowania portu w sekcji
`ports:` serwisu `webui` w `docker-compose.yml`.

### Panel nie pokazuje danych

Sprawdź `docker compose ps` i `docker compose logs webui`. Panel czyta pliki z katalogu
danych bota; świeżo po starcie kilka sekund bywa pusto.

### `429` i długie pauzy

To rate limit dostawcy. Dodaj `JUPITER_API_KEY`, zwiększ
`SCAN_SEC` albo uruchom mniej instancji.

### Bot nie otwiera żadnych pozycji

To często **poprawne** zachowanie — filtry są celowo ostre. Sprawdź:

- czy pule przechodzą `MIN_LIQ` i `MIN_AGE_MIN`,
- czy w logach nie ma `PAMIĘĆ blokuje` / `BLOKADA poślizg`,
- czy działa połączenie z API (komunikaty `Skan ...`).

### Straciłem pieniądze w LIVE

Zatrzymaj bota (`docker compose stop webui`), sprawdź `dex_live_trades.csv` i `dex_state.json`,
a następnie **nie uruchamiaj go ponownie bez analizy**. Kill switch blokuje
nowe wejścia po przekroczeniu limitu, ale nie cofa strat.

### Chcę zmienić strategię

Ramiona są w `ARMS` na początku `dex_bot.py`. Po zmianie przebuduj obraz
(`docker compose up -d --build`). Zmiana parametrów to zmiana zachowania bota —
najpierw przetestuj ją na papierze i porównaj raporty.

---

## 15. Stan projektu i zastrzeżenia

- Projekt jest eksperymentalny i rozwijany hobbystycznie.
- Domyślny tryb to papier; LIVE wymaga świadomej konfiguracji.
- Analityka ML jest opcjonalna i **nie wpływa** na autoryzację transakcji.
- Wyniki z papieru nie przenoszą się automatycznie na LIVE (inne slippage,
  opłaty, płynność, konkurencja).
- Nie ma gwarancji, że bot będzie zyskowny. Możesz stracić wszystkie środki.

Jeśli to czytasz pierwszy raz: zostaw tryb `quote`, zostaw go na kilka godzin,
przeczytaj raport i wróć do dokumentacji. Powodzenia — i uważaj na memecoiny.
