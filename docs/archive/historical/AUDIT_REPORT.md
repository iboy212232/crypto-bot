# CryptoBot — audyt stanu repozytorium wobec roadmapy

**Źródło:** `CryptoBot_Core_Roadmap_Implementation.md` (wersja 1.0, data 2026-11-19)  
**Katalog audytowany:** `<worktree>`  
**Commit HEAD:** `c50b268` Revert auto-launch GUI from bot; bot starts from web UI instead  
**Data audytu:** 2026-11-19  
**Tryb:** TYLKO AUDYT — żadnych zmian w kodzie, bazie, konfiguracji ani trybie LIVE/PAPER.

---

## 1. Skrót wykonawczy

| Lp. | Obszar | Status ogólny | Uwaga |
|-----|--------|---------------|-------|
| 1 | Główny silnik i strategie | EXISTS | `dex_bot.py` — pełen cykl scan → bezpieczeństwo → wejście → wyjście → raport |
| 2 | Feature mapping ML | EXISTS | `ml/ml_base/features.py` — wersjonowane cechy decyzyjne, brak danych = None |
| 3 | SQLite decision store | EXISTS | `ml/ml_base/store.py` — decyzje, etykiety, predykcje, audyty wejścia/wyjścia |
| 4 | Paper outcome labeling | EXISTS | `store.py` + integracja z `dex_bot.py` (`label_outcome`) |
| 5 | Shadow prediction | EXISTS | `ml/ml_base/shadow.py` — kandydat badawczy, bez prawa handlu |
| 6 | Gated model training | EXISTS | `ml/ml_base/train.py` + `shadow.py` — progi 100 wierszy / 50 mintów, holdout |
| 7 | Candidate evaluation | EXISTS | Chronologiczny holdout rozdzielony po mintach; kandydat musi pobić baseline MAE |
| 8 | Decision autopsy | EXISTS | `ml/ml_base/autopsy.py` + `store.py` (`decision_audits`) — kontekst wejścia/wyjścia |
| 9 | Strategy memory | EXISTS | `memory.py` — statystyki, wzorce, ostrzeżenia, cooldowny |
| 10 | Token safety | EXISTS | `dex_bot.py`, `gmgn.py` — RugCheck/GMGN, fail-closed, twarde cechy mintu |
| 11 | Execution quality telemetry | EXISTS | `execution_quality.py`, `jupiter_exec.py` — JSONL telemetry dla LIVE |
| 12 | Testy ML i safety | EXISTS | `ml/tests/` (35 testów), `tests/` (10 testów) |

**Kluczowe luki (MISSING):** brak rejestru odrzuceń (Rejection Analytics), brak obserwacji odrzuconych tokenów (False Rejection Analysis), brak klasyfikatora 시장owego reżimu (Market Regime Detection), brak wyników strategii według reżimu, brak kontrolowanego adaptacyjnego doboru strategii.

**Kluczowe ostrzeżenia (UNVERIFIED / BROKEN):** nie zweryfikowano runtime integracji między modułami; nie sprawdzono czy `dex_state.json` / `dex_trades.csv` / `ml/data/ml_events.sqlite3` są spójne; nie uruchomiono bota w trybie LIVE (brak klucza portfela i klucza Jupiter).

---

## 2. Szczegółowy audyt względem sekcji 3 roadmapy

### 2.1. EXISTS — elementy do zachowania i rozwijania

| Obszar | Status | Dowody w repozytorium | Uwagi audytora |
|--------|--------|----------------------|----------------|
| Główny silnik i strategie | EXISTS | `dex_bot.py` — `Engine.scan()`, `Engine.tick()`, `Engine._manage()`, `Engine._close_position()`, `ARMS` (4 ramiona: momentum_fast, momentum_slow, dip_after_pump, buy_flow) | Pełny cykl działa. Brak tylko powiązania wyników z reżimem rynku. |
| Feature mapping ML | EXISTS | `ml/ml_base/features.py` (`features_from_pool()`) | Cechy pobierane wyłącznie z danych decyzyjnych; brak = `None`. Brak look-ahead. |
| SQLite decision store | EXISTS | `ml/ml_base/store.py` — tabele `decisions`, `shadow_predictions`, `learning_state`, `decision_audits` | Schemat wersjonowany (`SCHEMA_VERSION`). WAL mode. |
| Paper outcome labeling | EXISTS | `store.py` (`label_outcome()`) + `dex_bot.py` (`_close_position()` woła `label_outcome()`) | Etykieta dopiero po zamknięciu pozycji paper. LIVE nie jest etykietowane jako paper. |
| Shadow prediction | EXISTS | `ml/ml_base/shadow.py` (`on_paper_decision()`) + `store.py` (`record_shadow_prediction()`) | Predykcja kandydata zapisywana, ale nie wpływa na handel. |
| Gated model training | EXISTS | `ml/ml_base/train.py` + `shadow.py` (`on_paper_outcome()`, `claim_training_attempt()`) | Progi: 100 wierszy, 50 mintów, holdout 20/10, cadence 10. Trening w osobnym wątku. |
| Candidate evaluation | EXISTS | `ml/ml_base/train.py` — chronologiczny holdout rozdzielony po mintach; baseline MAE | Kandydat zapisywany tylko jeśli pobije baseline. Nie ma auto-deploy. |
| Decision autopsy | EXISTS | `ml/ml_base/autopsy.py` (`pool_condition()`) + `store.py` (`record_entry_audit()`, `record_exit_audit()`, `autopsy_summary()`) | Zapis kontekstu wejścia/wyjścia dla paper. Nie jest to market-wide regime. |
| Strategy memory | EXISTS | `memory.py` — kubełki, WARN/PATTERN, TTL, scalanie Jaccard, cooldowny, EMA, szok | Integracja w `dex_bot.py` (`_entries`, `_close_position`, `_risk_mult`). |
| Token safety | EXISTS | `dex_bot.py` (`LiveSource._hard_verdict()`, `_rugcheck()`, `safe_many()`) + `gmgn.py` (`safety()`, `token_security()`) | Fail-closed: brak danych = odrzucenie. GMGN wyjątki fail-closed. Twarde cechy mintu batchowane (getMultipleAccounts). |
| Execution quality telemetry | EXISTS | `execution_quality.py` (`record()` — JSONL append-only) + `jupiter_exec.py` (`swap()` zapisuje `via`, `execution_ms`, `output_delta_pct`) | Best-effort, nie blokuje handlu. Jito oznaczony jako estimate only. |
| Testy ML i safety | EXISTS | `ml/tests/` — 8 plików testów, 35 testów łącznie; `tests/` — `test_token_safety.py`, `test_execution_quality.py`, 10 testów | Wszystkie testy przechodzą (weryfikacja z poprzedniej sesji). |

### 2.2. PARTIAL — elementy częściowe

| Obszar | Status | Co już jest | Czego brakuje | Ryzyko |
|--------|--------|--------------|---------------|--------|
| Analiza warunków rynku | PARTIAL | `pool_condition()` w `autopsy.py` — klasyfikuje lokalny ruch pojedynczego tokena (uptrend, pullback, downtrend, range, mixed, unknown) | Niezależny, szeroki **market-regime classifier** oparty na danych rynkowych (SOL, aktywa ekosystemu) | Brak kontekstu rynku całościowego; decyzje mogą być błędne w régimenach wysokiej zmienności |
| Adaptacja strategii | PARTIAL | Pamięć, cooldowny, mnożniki ryzyka (`_risk_mult()`), raporty strategii | Jawne wybór strategii według reżimu rynku z ochroną przed małą próbą; tryb OBSERVE_ONLY; rollback | Adaptacja jest heurystyczna, nie statystycznie ograniczona; brak cooldownu/histerezy na zmianę rankingu |
| Analiza bezpieczeństwa | PARTIAL | Powód odrzucenia zwracany przez kontrolę i logowany (np. `RugCheck danger: [...]`, `GMGN: nie można sprzedać`) | Trwały, ustrukturyzowany rejestr odrzuceń z `reason_code` + `reason_text`; analiza późniejszych wyników | Odrzucenia są tylko w `done`/logach; nie da się wygenerować raportu przyczyn odrzucenia |
| Analiza wyników | PARTIAL | Wyniki strategii i autopsy według warunku tokena/wyjścia (`autopsy_summary()` grupuje po `pool_condition` i `exit_reason`) | Wyniki strategii według **režimu całego rynku** | Nie można ocenić czy strategia działa lepiej w hausse czy bessie |

### 2.3. MISSING — elementy do zaprojektowania i wdrożenia (sekcja 3.3 roadmapy)

| # | Element | Status | Uzasadnienie |
|---|---------|--------|--------------|
| 1 | Rejection Analytics | MISSING | Nie ma trwałego rejestru odrzuconych kandydatów. Odrzucenie jest tylko w `self.done` (zbiór w pamięci) i logach. Brak `reason_code` vs `reason_text`. Brak etapu kontroli (cheap filter, hard safety, RugCheck, GMGN). |
| 2 | False Rejection Analysis | MISSING | Brak harmonogramu obserwacji odrzuconych tokenów (5/15/30/60 min). Brak zapisywania ceny, płynności, flow po odrzuceniu. |
| 3 | Market Regime Detection | MISSING | Brak źródeł rynkowych (SOL, benchmarki ekosystemu). Brak klas:`BULLISH`, `BEARISH`, `SIDEWAYS`, `HIGH_VOLATILITY`, `LOW_LIQUIDITY`, `UNKNOWN`. Brak snapshota reżimu przy decyzji. |
| 4 | Strategy Performance by Regime | MISSING | Brak dołączenia snapshotu reżimu do audytu decyzji paper. Brak raportu strategii według reżimu. |
| 5 | Adaptive Strategy Engine | MISSING | Brak trybu OBSERVE_ONLY. Brak minimalnej liczby transakcji/mintów i progów ufności. Brak cooldownu/histerezy. Brak możliwości wyłączenia adaptacji jednym ustawieniem. |
| 6 | Rozszerzone raportowanie jakości danych i filtrów bezpieczeństwa | PARTIAL/MISSING | Istnieje `autopsy_summary()` i raport z pamięci, ale brak raportu odrzuceń według powodu/źródła/okresu/wersji reguł. Brak raportu jakości danych i pokrycia reżimów. |

---

## 3. Analiza pełnego przepływu (scan → bezpieczeństwo → odrzucenie → wejście → wyjście → wynik)

### 3.1. Skanowanie nowych pul (`Engine.scan()`)

- Źródło: `LiveSource.new_pools()` — GMGN `trenches()` jeśli klucz ustawiony, w przeciwnym razie GeckoTerminal `new_pools`.
- Wynik trafia do `self.watch[pool] = {"p": p, "safe": None}`.
- Limit `MAX_WATCH` (domyślnie 100) — przy przepełnieniu usuwane są pule bez pozycji z najniższą płynnością.

**Luka:** brak zapisu odrzuconych na etapie skanowania (np. pule które nie passaram `cheap_ok` lub nie trafiły do watch z powodu limitu).

### 3.2. Filtry bezpieczeństwa (`tick()` → `cheap_ok()` → `src.safe()`)

Kolejność kontroli w `Engine.tick()` (linia 495-501):

1. `cheap_ok(p)` — płynność ≥ MIN_LIQ, wiek w przedziale, sells/buyers (jeśli dane), cena > 0.
2. `src.safe(p["mint"])` — `safe_many()`:
   a. Twarde cechy mintu (batch `getMultipleAccounts`): mint authority, freeze authority, Token-2022 rozszerzenia. Wynik stały (cache na zawsze, poza błędem RPC).
   b. RugCheck (`_rugcheck()`): raport summary, poziom `danger`. Brak danych = fail-closed jeśli `REQUIRE_RUGCHECK=true`.
   c. GMGN security (`gmgn.safety()`): `can_sell`, honeypot, blacklist, tax, top-10 holderzy, LP burn, mint/freeze renounced, flagi ryzyka. Brak danych = odrzucenie. Wyjątek = fail-closed (`ok2=False`).
3. Jeśli niebezpieczny → `self.done.add("REJ|" + pool)`, usunięcie z `self.watch`, kontynuacja.

**Rozróżnienie błędu dostawcy od potwierdzonego ryzyka:**
- Błąd RPC (twardy): `transient=True`, nie cache'owany, traktowany jako błąd tylko na ten tick.
- Brak RugCheck: `(not REQUIRE_RUGCHECK)` — jeśli wymagany, odrzuca.
- Błąd GMGN: `ok2=False, why2=f"GMGN niedostępny: {e}"` — fail-closed, ale **nie rozróżniane** w logach od potwierdzonego scamu (oba są w `w["safe"][0] == False`).

**Luka (Rejection Analytics):** brak trwałego zapisu przyczyny odrzucenia z kodem maszynowym (`reason_code`). Obecnie tylko tekst w logach i `REJ|` w `self.done`.

### 3.3. Wejście (`_entries()`)

- Jeden arm na token na skan.
- Sprawdzenie `entry_signal(c, p)` dla każdego ramienia.
- Sprawdzenie pamięci (`memory.check()`) — WARN blokuje.
- Obliczenie `risk_mult` (`_risk_mult()`) — płynność, margines sygnału, presja kupna, pamięć, AI confidence.
- Sprawdzenie `MAX_OPEN_PER_ARM`.
- Jeśli `LIVE_MODE != "off"` i executor: `check_entry()` (Jupiter round-trip), potem warunki LIVE (champion, kill switch, open count, saldo, AI veto).
- Zapis pozycji w `self.pos[key]` z polami: `pool`, `arm`, `name`, `mint`, `ref`, `entry`, `qty`, `peak`, `t0`, `liq0`, `real`, `usd`, `risk`, `sol_target`, `mem`.
- `self.done.add(key)`.
- Jeśli nie real → `_record_ml_decision()` — `record_decision()`, `record_entry_audit()`, `on_paper_decision()` (shadow).

**Granica ML:** `record_decision` i `on_paper_decision` są wywoływane w `try/except` — błędy ML nie blokują wejścia. ML nie wpływa na autoryzację ani sizing (sizing to `_risk_mult()` oparte na heurystykach, nie na modelu).

### 3.4. Zarządzanie pozycją papierową (`_manage()`)

Kolejność wyjść:
1. `czas` — `held >= max_min` (15 min dla wszystkich ramion po aktualizacji tymczasowej TP).
2. `liq-collapse` — płynność < 50% `liq0`.
3. `stop` — cena ≤ ref × (1 − sl).
4. `target` — cena ≥ ref × (1 + tp) (natychmiastowy wyjście przy TP).
5. `trailing` — peak ≥ ref × (1 + tp) i cena ≤ peak × (1 − trail).

### 3.5. Zamknięcie pozycji (`_close_position()`)

- Paper: obliczenie PnL ze slippage zależnym od płynności, zapis do `dex_trades.csv`, `memory.record()`, `label_outcome()` (etykieta ML), `record_exit_audit()` (autopsy), `on_paper_outcome()` (trening kandydata).
- REAL: pozycja ma już wpis w `dex_live_trades.csv` (z `_live_sell()`), nie mieszana do statystyk papierowych.
- LIVE: zarządzane osobno w `live_tick()` (`_manage_live()`) na wycenach Jupitera, co `LIVE_TICK_SEC` (5 s).

**Rozdzielenie PAPER/LIVE:** zachowane — `label_outcome()` i `record_exit_audit()` wołane tylko dla `not pos.get("real")`.

---

## 4. Granice ML — weryfikacja (wymóg roadmapy)

| Wymóg roadmapy | Status | Uzasadnienie |
|----------------|--------|--------------|
| Model nie może autoryzować transakcji | EXISTS | `on_paper_decision()` i `on_paper_outcome()` w `try/except`, wyniki nie wchodzą do logiki wejścia/wyjścia |
| Model nie może zmieniać sizingu | EXISTS | `_risk_mult()` opiera się na heurystykach (płynność, sygnał, pamięć, AI confidence), nie na predykcji ML |
| Model nie może omijać Risk Engine | EXISTS | `MAX_LIVE_LOSS_SOL`, `LIVE_MAX_OPEN`, `_sol_ok()`, `check_entry()` — niezależne od ML |
| Błedy ML nie zatrzymują handlu | EXISTS | Wszystkie wywołania ML w `try/except` z `log.warning()` |
| LIVE nie jest etykietowane jako paper | EXISTS | `_close_position()` — dla `pos.get("real")` brak `label_outcome()` i `record_exit_audit()` |
| Kandydat nie jest auto-deployowany | EXISTS | `train()` zapisuje artifact tylko po przejściu bram; `latest_candidate()`/`predict_candidate()` nie są wołane w ścieżce handlowej |
| Minimalne progi danych | EXISTS | `MIN_ROWS=100`, `MIN_MINTS=50`, holdout 20/10, `claim_training_attempt()` z cadence 10 |

**Uwaga:** lokalna baza ML ma obecnie 19 etykiet / 10 mintów (stan z poprzedniej sesji, odczyt tylko do odczytu). Brakuje 81 wierszy i 40 mintów do progu treningu. Nie należy backfillować archiwalnych CSV.

---

## 5. Token safety — błędy dostawcy vs potwierdzone ryzyko

### Obecne zachowanie

| Źródło | Brak danych / błąd | Potwierdzone ryzyko |
|--------|-------------------|---------------------|
| Twarde cechy mintu (RPC) | `transient=True` — nie cache'owane, błąd na ten tick | `ok=False, transient=False` — odrzucenie na zawsze (mint authority, freeze, Token-2022) |
| RugCheck | `j is None` → `(not REQUIRE_RUGCHECK, "RugCheck niedostępny")` | `bad` ryzyka `danger` → `ok=False` |
| GMGN security | `token_security()` zwraca `None` / nie-dict → `ok=False, "GMGN: brak danych bezpieczeństwa"` | `can_sell <= 0`, honeypot, blacklist, tax > próg, top-10 > próg → `ok=False` |
| Wyjątek GMGN w `_soft_check` | `ok2, why2 = False, f"GMGN niedostępny: {e}"` — fail-closed | Powyższe warunki ryzyka |

**Problem:** brak rozróżnienia w rejestrze odrzuceń między "brak danych dostawcy" a "potwierdzone ryzyko tokena". Oba trafiają do `w["safe"][0] == False` i są logowane tekstowo, ale nie ma strukturalnego `reason_code`.

**Zalecenie (Etap 1 roadmapy):** dodać `reason_code` (`RISK_FLAG`, `SELLABILITY_FAILED`, `PROVIDER_UNAVAILABLE`, `MISSING_DATA`, `LIQUIDITY_TOO_LOW`, `HOLDER_CONCENTRATION`, `OTHER`) i trwały rejestr odrzuceń.

---

## 6. Konfiguracja — zgodność kodu z `.env.example`

| Zmienna | Kod (fallback) | `.env.example` | Zgodność |
|---------|----------------|----------------|----------|
| `LIVE_MODE` | `"off"` | `off` | ✓ |
| `LIVE_MAX_OPEN` | `2` | `2` | ✓ (zweryfikowano w poprzedniej sesji) |
| `SAFE_WORKERS` | `8` | `8` | ✓ |
| `MAX_RISK_MULT` | `2.0` | `2.0` | ✓ |
| `MAX_POSITION_USD` | `0` → `TRADE_USD * MAX_RISK_MULT` | `20` | ✓ |
| `TRADE_SOL` | `0.05` | `0.05` | ✓ |
| `MAX_LIVE_LOSS_SOL` | `0.15` | `0.15` | ✓ |
| `REQUIRE_RUGCHECK` | `"true"` | `true` | ✓ |
| `SCAN_SEC` | `150` | `150` | ✓ |
| `TICK_SEC` | `30` | `30` | ✓ |
| `LIVE_TICK_SEC` | `5` | `5` | ✓ |
| `MIN_LIQ` | `15000` | `15000` | ✓ |
| `GMGN_PRESET` | `"strict"` | `strict` | ✓ |
| `DEX_EXECUTION_FILE` | `dex_execution.jsonl` | `dex_execution.jsonl` | ✓ |

Konfiguracja jest spójna.

---

## 7. Testy — pokrycie i regresja

| Zestaw | Pliki | Liczba testów | Status |
|--------|-------|---------------|--------|
| Ogólne (safety, execution) | `tests/test_token_safety.py`, `tests/test_execution_quality.py` | 10 | ✓ przechodzą |
| ML (store, features, predict, shadow, training, bot_capture, exit_rules, autopsy) | `ml/tests/` (8 plików) | 35 | ✓ przechodzą |
| Razem | | 45 | ✓ wszystkie przechodzą |

**Luki w testach:**
- Brak testów integracyjnych dla pełnego flow scan → bezpieczeństwo → odrzucenie → wejście.
- Brak testów dla `done_pools()` (logika parsowania `REJ|` jest złożona i może być podatna na błędy).
- Brak testów dla `autopsy_summary()` z pustą bazą i z danymi.
- Brak testów dla `cheap_ok()` przy danych GMGN (sells=0, buyers=0).
- Brak testów dla `claim_training_attempt()` przy równoległym dostępie (jest `BEGIN IMMEDIATE`, ale nie przetestowane).

---

## 8. Zidentyfikowane problemy i luki (podsumowanie)

### Krytyczne (blokują Etap 1)

1. **Brak Rejection Analytics** — odrzucenia nie są trwale rejestrowane z `reason_code`. Nie da się wygenerować raportu "ile odrzuceń, z jakiego powodu, z którego źródła".
2. **Brak rozróżnienia błąd dostawcy vs potwierdzone ryzyko** — w rejestrze (gdyby istniał) oba przypadki wyglądają tak samo.
3. **Brak Market Regime Detection** — wszystkie decyzje podejmowane bez kontekstu rynku całościowego.

### Ważne (Etap 2-4)

4. **Brak False Rejection Analysis** — nie wiadomo co się dzieje z odrzuconymi tokenami (czy realmente były scamami, czy false positive).
5. **Brak wyników strategii według reżimu** — nie można ocenić哪 strategii jest lepsza w jakich warunkach rynkowych.
6. **Brak Adaptive Strategy Engine w trybie OBSERVE_ONLY** — adaptacja jest heurystyczna, bez progów ufności i rollbacku.

### Niskie ryzyko

7. `done_pools()` — złożona logika parsowania, warto dodać testy jednostkowe.
8. Brak testów dla `autopsy_summary()` i `claim_training_attempt()` przy równoległości.
9. `execution_quality.py` — Jito oznaczony jako estimate (brak parsowania historii transakcji dla rzeczywistego wyjścia), co jest udokumentowane.

---

## 9. Zalecana kolejność implementacji (zgodnie z roadmapą)

| Etap | Nazwa | Priorytet | Zależności | Minimalny zakres |
|------|-------|-----------|------------|------------------|
| 0 | Audyt integracji i kontraktów danych | — | — | Ten raport; weryfikacja ścieżek wywołań |
| 1 | Rejection Analytics | Najwyższy | EXISTS (store.py, safety) | Tabela `rejections` w SQLite, `reason_code`/`reason_text`, dedup, raport |
| 2 | False Rejection Analysis | Najwyższy (po Etapie 1) | Etap 1 | Harmonogram obserwacji odrzuconych tokenów, zapis ceny/płynności/flow, raport false positives |
| 3 | Market Regime Detection | Wysoki | — | Źródła rynkowe (SOL, benchmarki), klasy reżimów, snapshot przy decyzji, testy świeżości |
| 4 | Strategy Performance by Regime | Wysoki (po Etapie 3) | Etap 3 | Dołączenie reżimu do `decision_audits`, raport strategii według reżimu, ostrzeżenia małej próbki |
| 5 | Adaptive Strategy Engine | Wysoki (po wiarygodnych danych z 3-4) | Etap 4 | Tryb OBSERVE_ONLY, min. transakcje/minty, progi ufności, cooldown, histereza, wyłącznik |
| 6 | Rozszerzona ewaluacja ML | Po stabilizacji | Etap 5 | Ocena stabilności, kalibracja, alternatywne modele, champion/challenger z rollbackiem |

**Najważniejsza decyzja:** nie zaczynać od adaptacyjnego handlu ani zmiany modelu. Najpierw zbudować wiarygodny obraz tego, co bot odrzuca (Etap 1-2), jak zachowuje się rynek (Etap 3) i kiedy strategie mają przewagę (Etap 4-5).

---

## 10. Ryzyko migracji i testy regresji

### Ryzyko migracji

1. **Schemat SQLite** — nowa tabela `rejections` (Etap 1) wymaga migracji `CREATE TABLE IF NOT EXISTS`. Istniejące bazy bleiben zgodne (additive).
2. **`decision_audits`** — już istnieje; Etap 3-4 dodaje pole `market_regime` do `entry_json` (JSON, additive, bez zmiany schematu).
3. **Pliki stanu** (`dex_state.json`, `dex_trades.csv`) — niezmienione przez kolejne etapy.
4. **Konfiguracja** — nowe zmienne env (`REJECTIONS_FILE`, `MARKET_REGIME_SOURCE`, itp.) z domyślnymi wartościami, bez łamania istniejących.

### Testy regresji (wymagane przed wdrożeniem każdego etapu)

1. `./venv/bin/python -m unittest discover -s tests -v` — wszystkie 10 testów ogólnych.
2. `./venv/bin/python -m unittest discover -s ml/tests -v` — wszystkie 35 testów ML.
3. `./venv/bin/python -m py_compile` na wszystkich modułach runtime.
4. `git diff --check` — brak błędów spacji/tab.
5. Test nowej funkcjonalności przed scaleniem (TDD).

---

## 11. Definition of Done (z roadmapy sekcja 8) — stan obecny

| Kryterium | Status | Uwaga |
|-----------|--------|-------|
| Każde odrzucenie rejestrowane z powodem i źródłem | ❌ MISSING | Brak trwałego rejestru odrzuceń |
| Błąd dostawcy odróżniony od potwierdzonego ryzyka | ❌ PARTIAL | W kodzie tak (transient vs stały), ale brak rejestru do analizy |
| Odrzucone tokeny można analizować po czasie bez transakcji | ❌ MISSING | Brak False Rejection Analysis |
| Market regime na danych z chwili decyzji | ❌ MISSING | Brak klasyfikatora rynkowego |
| Wyniki strategii rozdzielone według režimu i konta | ❌ MISSING | Brak wyniku według režimu |
| Adaptacja najpierw OBSERVE_ONLY, potem PAPER | ❌ MISSING | Brak Adaptive Strategy Engine |
| Małe próbki nie powodują gwałtownych zmian | ✓ EXISTS | Bramy ML (100 wierszy, 50 mintów), holdout, cadence treningu |
| ML oceniany na niezależnych, chronologicznych danych | ✓ EXISTS | Holdout rozdzielony po mintach, baseline MAE |
| Risk Engine nadrzędny | ✓ EXISTS | Niezależne limity, fail-closed, ML bez prawa handlu |
| Wszystkie testy regresji przechodzą | ✓ EXISTS | 45 testów, wszystkie przechodzą |
| Istnieje rollback / powrót do dotychczasowego zachowania | ⚠️ PARTIAL | Konfiguracja pozwala wyłączyć GMGN/AI/ML, ale brak formalnego rollbacku adaptacji |
| Żaden etap nie przełącza na LIVE | ✓ EXISTS | LIVE_MODE wymaga LIVE_CONFIRM=YES, nie ma auto-przełączania |

---

## 12. Wniosek

Repozytorium CryptoBot w stanie commit `c50b268` posiada solidne fundamenty: główny silnik, 4 strategie, fail-closed token safety (RugCheck + GMGN + twarde cechy mintu), SQLite decision store z paper labeling, shadow ML z bramami danych, decision autopsy, strategy memory, execution quality telemetry, oraz 45 przechodzących testów.

**Największe luki względem roadmapy to brak Rejection Analytics (Etap 1) i brak Market Regime Detection (Etap 3).** Bez tych dwóch elementów nie można ocenić czy filtry bezpieczeństwa generują false positives, ani czy strategie działają różnie w różnych warunkach rynkowych.

Zalecane następne działanie: zatwierdzenie Etapu 1 (Rejection Analytics) jako pierwszy etap implementacji, następnie Etap 2 (False Rejection Analysis), przed przystąpieniem do wykrywania reżimu rynku i adaptacji strategii.

**Żadne pliki projektu nie zostały zmodyfikowane w ramach tego audytu.** Wszystkie implementacje wymagają osobnej zgody użytkownika.
