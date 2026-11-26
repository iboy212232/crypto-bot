# CryptoBot — audyt stanu repozytorium wobec specyfikacji
# „Autonomiczny dobór i adaptacja strategii"

**Źródło:** `CryptoBot_autonomiczny_dobor_i_adaptacja_strategii.md` (specyfikacja projektowa)
**Katalog audytowany:** `D:\vibecoding\projekty\cryptobot`
**Commit HEAD (po pull):** `6ea7da1` docs: update README, project map and issue notes
**Data audytu:** 2026-11-26
**Tryb:** TYLKO AUDYT — żadnych zmian w kodzie, bazie, konfiguracji ani trybie LIVE/PAPER.

---

## 1. Skrót wykonawczy

Repozytorium przeszło znaczący rozwój od poprzedniego audytu (`AUDIT_REPORT.md`, commit `c50b268`): dodano
Market Regime Detection, Strategy Performance by Regime, Adaptive Strategy Engine (OBSERVE_ONLY), Rejection Analytics,
False Rejection (observer), rozszerzone metryki, testy (62 runtime + 296 ML = 358, wszystkie przechodzą). Jednak
**żaden z nowych modułów nie jest jeszcze wpięty w ścieżkę wykonawczą bota** w stopniu, który zmieniałby zachowanie
handlu: adaptacja działa w trybie obserwacyjnym, a `PAPER_ADAPTIVE_MODE` domyślnie wyłączone. Brakuje wspólnego
kontraktu strategii (Manifest/Signal), alokacji kapitału, parametrów adaptowalnych, trybu `WAIT`, selekcji wielu
strategii, GUI dla nowych analityk i wersjonowania danych treningowych.

| Lp. | Obszar (wg specyfikacji) | Status ogólny | Uwaga |
|-----|--------------------------|---------------|-------|
| 1 | Market Intelligence Engine | PARTIAL | pozyskiwanie danych + reżim (SOL), cechy per token; brak wspólnego snapshotu i quality score |
| 2 | Predictive Intelligence / ML Engine | PARTIAL | shadow + candidate + holdout; brak auto-promocji i niepewności per predykcja |
| 3 | Strategy Intelligence Engine | PARTIAL | ranking observe-only + performance by regime; brak Manifest/Signal, WAIT, alokacji |
| 4 | Autonomous Decision & Risk Engine | EXISTS | niezależne limity, circuit breakers, fail-closed, veto AI |
| 5 | Execution & Reliability Engine | EXISTS/PARTIAL | Jupiter swap, retry/backoff; częściowe potwierdzanie wykonania |
| 6 | Learning & Evolution Engine | PARTIAL | store + labeling + training candidate; brak auto-promocji/rollback modelu |
| 7 | Wspólny kontrakt strategii (Manifest/Signal) | MISSING | ARMS hardcoded w `dex_bot.py`, brak rejestru/wersji |
| 8 | Proces autonomicznego doboru (6 kroków) | PARTIAL | kroki 1-2-3 częściowo; 4-5-6 niezautomatyzowane |
| 9 | Trzy poziomy adaptacji | PARTIAL | wybór strategii observe-only; brak parametrów i rozwoju strategii |
| 10 | Ochrona przed chaotycznym przełączaniem | PARTIAL | cooldown/histereza/max priority change; brak limitu zmian w okresie |
| 11 | Metryki oceny | PARTIAL | wiele metryk; brak profit factor, expectancy, czasu trzymania, stabilności |
| 12 | Dane i pamięć decyzyjna | PARTIAL | store + audits + rejections; brak wersji strategii/parametrów i wyniku po horyzoncie |
| 13 | Auto uczenie/walidacja/wdrażanie | PARTIAL | pipeline do shadow; brak auto-promocji i rollbacku modelu |
| 14 | Tryby działania (Research/Backtest/Shadow/Paper/Live) | PARTIAL | brak Backtest; Shadow/Paper/Live są |
| 15 | Bezpieczeństwo i fallback | EXISTS/PARTIAL | kill switch, halted; brak ręcznego stopu strategii w runtime |
| 16 | Monitoring i GUI | MISSING | GUI nie pokazuje żadnych nowych analityk |

---

## 2. Szczegółowy audyt względem sekcji specyfikacji

### 2.1 Silniki docelowe (sekcja 2)

#### 2.1.1 Market Intelligence Engine — PARTIAL
- **Jest:** `LiveSource.new_pools()` / `multi()` pobierają i normalizują pule (GeckoTerminal/DexScreener/GMGN) do wspólnego słownika (`parse_pool`, `parse_ds_pair`). `market_regime.classify_regime()` rozpoznaje 6 reżimów (BULLISH/BEARISH/SIDEWAYS/HIGH_VOLATILITY/LOW_LIQUIDITY/UNKNOWN) z timestampem, świeżością, kompletnością i źródłami. `features_from_pool()` w `ml/ml_base/features.py` buduje cechy decyzyjne.
- **Częściowo:** świeżość/kompletność oceniana jest głównie dla reżimu SOL (Coingecko), nie dla całego rynku memecoinów; brak jednego wspólnego snapshotu używanego przez wszystkie silniki (reżim jest klasyfikowany per decyzja z `_fetch_sol_market_data()`). Spread nie jest jawną cechą; przepływ kupna/sprzedaży jest (buys/sells/buyers/sellers).
- **Brakuje:** wspólny, oznaczony czasem snapshot danych dla pozostałych silników; quality score danych; rozpoznawanie reżimu na danych ekosystemu, a nie tylko SOL.

#### 2.1.2 Predictive Intelligence / ML Engine — PARTIAL
- **Jest:** `shadow.py` zapisuje predykcje kandydata (`on_paper_decision`, `on_paper_outcome`); `train.py` trenuje model z holdoutem rozdzielonym po mintach; `evaluation.py` liczy MAE, drift, stabilność, kalibrację; ML nigdy nie autoryzuje transakcji (weryfikacja w `AUDIT_REPORT.md` sekcja 4).
- **Częściowo:** brak jawnej estymacji prawdopodobieństwa powodzenia sygnału i ryzyka (tylko estimated return); niepewność predykcji nie jest zwracana do silnika decyzyjnego; wersja modelu zapisywana w artifactach, ale nie w audycie decyzji.
- **Brakuje:** auto-promocja modelu (kandydat zapisywany, ale nie wdrażany); wykrywanie driftu w runtime (tylko offline).

#### 2.1.3 Strategy Intelligence Engine — PARTIAL
- **Jest:** `adaptive_strategy.compute_adaptive_ranking()` liczy ranking ramion per reżim z uncertainty-adjusted score (mean − z·std/√n), min. próbki, cooldown, histereza, max priority change, kill switch. `strategy_performance_by_regime()` agreguje wyniki per strategia×reżim. `PAPER_ADAPTIVE_MODE` filtruje dozwolone ramiona w `_entries()`.
- **Częściowo:** brak Strategy Manifest (wersje/parametry/ograniczenia ramion są hardcoded w `ARMS`); brak formalnego Strategy Signal; brak jawnego `WAIT` (fallback do baseline); brak alokacji kapitału; brak wyłączania/pauzowania ramion na podstawie wyników (tylko filtracja przez profil).
- **Brakuje:** contextual bandit (specyfikacja wymienia jako kandydat do weryfikacji — niezaimplementowany).

#### 2.1.4 Autonomous Decision & Risk Engine — EXISTS
- **Jest:** `_live_risk_ok()`, `_sol_ok()`, `_live_open_count()`, `_enforce_limits()`, `_hard_limit_breached()`, `halted`/`halt_reasons`, `MAX_LIVE_LOSS_SOL`, `MAX_DAILY_LOSS_SOL`, `MAX_POS_LOSS_SOL`, `MAX_LIVE_DRAWDOWN_SOL`, `MAX_POOL_EXPOSURE_SOL`, AI veto (`ai_advisor.allow()`), champion gating (`_is_live_arm()`). Fail-closed przy braku danych.
- **Częściowo:** brak formalnego obiektu decyzji BUY/SELL/HOLD/WAIT/REJECT z powodem (decyzje są rozproszone w logice).

#### 2.1.5 Execution & Reliability Engine — PARTIAL
- **Jest:** `jupiter_exec.swap()`, `check_entry()` (round-trip), `execution_quality.record()` (JSONL telemetry), `reconcile()` po restarcie, retry/backoff w `get_json()`.
- **Częściowo:** obsługa duplikatów/niejednoznacznych statusów nie jest jawnie zaimplementowana; weryfikacja wykonania (fees/slippage) best-effort.

#### 2.1.6 Learning & Evolution Engine — PARTIAL
- **Jest:** `store.py` (decisions, audits, rejections, shadow, learning_state), `label_outcome()`, `on_paper_outcome()` uruchamia trening kandydata, `claim_training_attempt()` z cadence.
- **Częściowo:** brak auto-promocji i rollbacku modelu; brak wersjonowania danych treningowych (tylko `SCHEMA_VERSION`); brak historii wersji modeli.

### 2.2 Wspólny kontrakt strategii (sekcja 3) — MISSING
- Brak Strategy Manifest (strategy_id, wersja, status, typ, rynki, dane, warunki, parametry z zakresami, płynność, profil ryzyka, horyzont, wersja kodu/konfiguracji, data walidacji). `ARMS` to słownik parametrów bez metadanych.
- Brak Strategy Signal (strategy_id, wersja, aktywo, kierunek, timestamp, ważność, confidence, powody, poziomy, rekomendowane ryzyko, id snapshotu).
- **Rekomendacja:** zaprojektować `StrategyManifest`/`StrategySignal` i zarejestrować 4 ramiona.

### 2.3 Proces autonomicznego doboru (sekcja 4) — PARTIAL
- Krok 1 (rozpoznanie rynku): market regime + cechy — częściowo (sekcja 2.1.1).
- Krok 2 (kwalifikacja): `cheap_ok`, safety, memory WARN, `_adaptive_allowed_arms()` — częściowo.
- Krok 3 (ocena dopasowania): adaptive score z uncertainty; brak korelacji strategii i ograniczeń portfela.
- Krok 4 (wybór): ranking observe-only; brak `WAIT` jako jawnego stanu; brak selekcji wielu strategii.
- Krok 5 (alokacja kapitału): brakuje (sizing to `_risk_mult` heurystyka, nie rekomendacja Strategy Intelligence).
- Krok 6 (monitorowanie): raporty, observer, drift — częściowo.

### 2.4 Trzy poziomy adaptacji (sekcja 5) — PARTIAL
- Poziom 1 (wybór strategii): adaptive ranking observe-only — częściowo.
- Poziom 2 (dostosowanie parametrów): **brakuje** (brak optymalizacji parametrów z min/max/krokiem/walidacją/limitem częstotliwości).
- Poziom 3 (rozwój strategii): candidate model — częściowo (brak nowej strategii jako kandydata).

### 2.5 Ochrona przed chaotycznym przełączaniem (sekcja 6) — PARTIAL
- **Jest:** min. próbkę (`min_trades`/`min_mints`), minimalna przewaga (`max_priority_change`), histereza (`apply_hysteresis`), cooldown (`cooldown_active`), kill switch, odróżnianie reżimu UNKNOWN.
- **Brakuje:** limit liczby zmian w określonym czasie; odróżnianie rzeczywistej zmiany reżimu od szumu (brak detekcji zmiany reżimu z potwierdzeniem); zapis powodu każdej zmiany (częściowo w `rationale`).

### 2.6 Metryki oceny (sekcja 7) — PARTIAL
- **Jest:** zwrot netto (paper z modelem poślizgu), win rate, mediana, max drawdown, liczba transakcji/mintów, wyniki wg reżimu, koszty wykonania (live), exit reasons, stabilność (evaluation).
- **Brakuje:** profit factor, expectancy, średnią wygraną/stratę, czas trzymania pozycji, wyniki wg płynności/aktywa, niewykonane sygnały i powody w jednym raporcie.

### 2.7 Dane i pamięć decyzyjna (sekcja 8) — PARTIAL
- **Jest:** `decision_audits` z entry/exit JSON, regime, mode, timestamp; `rejections` z reason_code/reason_text; `memory_events`/`memory_lessons`.
- **Częściowo:** brak wersji strategii/parametrów w audycie; brak wersji modelu ML; brak rankingu kandydatów i uzasadnienia wyboru; brak decyzji Risk Engine z powodem per transakcja; brak wyniku po horyzoncie; brak wersjonowania danych treningowych.

### 2.8 Auto uczenie/walidacja/wdrażanie (sekcja 9) — PARTIAL
- **Jest:** kontrola jakości danych (features None przy braku), wykrycie potrzeby treningu (cadence), trening historyczny, holdout chronologiczny po mintach, porównanie z baseline MAE, shadow predictions, monitoring (evaluation drift).
- **Brakuje:** shadow/paper w pełnym przepływie (shadow tylko predykcje, nie decyzje); automatyczna promocja; rollback modelu; progi liczbowe ustalone (są progi 100 wierszy/50 mintów, ale nie dla promocji).

### 2.9 Tryby działania (sekcja 10) — PARTIAL
- **Jest:** Research (analityka/autopsy), Shadow (`shadow.py`), Paper (domyślny), Live (`LIVE_MODE=live`).
- **Brakuje:** Backtest (brak silnika backtestowego na danych historycznych).

### 2.10 Bezpieczeństwo i fallback (sekcja 11) — PARTIAL
- **Jest:** zatrzymanie otwierania pozycji (halted), ograniczenie alokacji (MAX_*), wyłączenie adaptacji (kill switch), `WAIT`-podobne zachowanie przy UNKNOWN/błędnych danych (adaptive baseline), circuit breaker, ręczny stop bota (GUI start/stop).
- **Brakuje:** ręczne wyłączenie pojedynczej strategii w runtime; automatyczne wycofanie nowej wersji modelu.

### 2.11 Monitoring i GUI (sekcja 12) — MISSING
- `gui/app.py` udostępnia `/api/state`, `/api/watchlist`, `/api/setup`, `/api/start`, `/api/stop`. Nie pokazuje reżimu, rankingu, próbek, niepewności, alokacji, przełączeń, kwarantanny, wersji modelu, statusu treningu/shadow/paper/promocji/rollbacku, alertów driftu/regresji/circuit breakerów.
- **Wymaga:** rozbudowa panelu o nowe endpointy i widoki.

### 2.12 Kryteria akceptacji (sekcja 13) — PARTIAL
1. Wspólny kontrakt i wersjonowanie strategii — **MISSING** (brak Manifest/Signal).
2. Snapshot rynku z timestampem i jakością — **PARTIAL** (reżim ma, ale nie wspólny snapshot).
3. Odrzucanie strategii niespełniających wymagań danych/płynności/bezpieczeństwa — **PARTIAL** (filtracja ramion przez adaptive profil, ale nie per-strategia).
4. Ranking uwzględnia zwrot netto, ryzyko, próbkę i niepewność — **PARTIAL** (adaptive score tak, ale tylko observe-only).
5. Wybór jednej strategii, kilku albo `WAIT` — **PARTIAL** (ranking, brak `WAIT` i multi).
6. Zmiana wyboru po zmianie rynku bez nadmiernego przełączania — **PARTIAL** (cooldown/histereza).
7. Alokacja respektuje limity i korelację ekspozycji — **PARTIAL** (limity LIVE są, korelacja nie).
8. Risk Engine może zablokować każdą rekomendację — **EXISTS**.
9. Decyzje odtwarzalne z logów i danych — **PARTIAL**.
10. Nowe parametry/modele przechodzą walidację i shadow/paper — **PARTIAL**.
11. Wykrywanie regresji i rollback/kwarantanna — **PARTIAL**.
12. Awaria danych/modelu/API uruchamia bezpieczny fallback — **PARTIAL**.
13. Wyniki mierzone po kosztach i porównywane z baseline'em — **PARTIAL**.
14. Testy obejmują różne warunki rynkowe — **PARTIAL** (testy jednostkowe, brak testów integracyjnych pełnego flow).

---

## 3. Zidentyfikowane luki (podsumowanie)

### Krytyczne (blokują Etap 1-2 specyfikacji)
1. **Brak wspólnego kontraktu strategii (Manifest/Signal)** — ramiona hardcoded, brak wersji/parametrów.
2. **Brak `WAIT` jako jawnego stanu decyzji** i selekcji wielu strategii.
3. **Brak alokacji kapitału** rekomendowanej przez Strategy Intelligence.
4. **Brak adaptacji parametrów** (poziom 2) i rozwoju strategii (poziom 3).

### Ważne (Etap 3-4)
5. **Adaptive engine nie wpływa na wykonanie** (tylko OBSERVE_ONLY / opcjonalne filtrowanie ramion); brak promocji/rollbacku modelu.
6. **Brak Backtest** i trybu testów na danych historycznych.
7. **GUI nie pokazuje nowych analityk** (reżim, ranking, próbki, niepewność, alokacja, przełączenia, kwarantanna, wersja modelu, statusy).
8. **Brak wersjonowania danych treningowych** i historii wersji modeli.

### Niskie ryzyko
9. Brak profit factor, expectancy, czasu trzymania w metrykach.
10. Brak limitu liczby zmian strategii w okresie.
11. Brak ręcznego wyłączenia pojedynczej strategii w runtime.

---

## 4. Zalecana kolejność (zgodnie z specyfikacją, sekcja 14)

| Etap | Nazwa | Status | Następny krok |
|------|-------|--------|---------------|
| 0 | Audyt repozytorium | ✅ Wykonany (ten raport) | — |
| 1 | Kontrakt i dane | PARTIAL | Zaprojektować Strategy Manifest/Signal, dodać wersje/parametry do audytu |
| 2 | Strategy Intelligence w trybie obserwacyjnym | PARTIAL | Rozszerzyć adaptive o WAIT, multi-select, alokację (observe-only) |
| 3 | Autonomiczny wybór w paper/shadow | PARTIAL | Wpiąć adaptive w `_entries()` (PAPER_ADVISORY), dodać histerezę/cooldown |
| 4 | Adaptacja i uczenie | PARTIAL | Ograniczona optymalizacja parametrów, walk-forward, promocja/rollback, drift |
| 5 | Kontrolowane live | NIE ROZPOCZĘTE | Po spełnieniu kryteriów akceptacji |

---

## 5. Weryfikacja testów

- Runtime: `python -m unittest discover -s tests` → **62 testów, OK**.
- ML: `python -m unittest discover -s ml/tests` → **296 testów, OK (6 skipped)**.
- Łącznie: **358 testów przechodzą**.
- Brak testów integracyjnych dla pełnego flow scan → bezpieczeństwo → odrzucenie → wejście → wyjście.

---

## 6. Wniosek

Repozytorium ma solidne fundamenty (silnik, 4 strategie, fail-closed safety, store, shadow ML, memory, rejection analytics,
market regime, strategy performance by regime, adaptive ranking observe-only) i 358 przechodzących testów. Jednak
**autonomiczny dobór strategii nie jest jeszcze operacyjny**: działa w trybie obserwacyjnym, nie zmienia zachowania
bota, brakuje wspólnego kontraktu strategii, alokacji kapitału, adaptacji parametrów, `WAIT`, selekcji wielu strategii,
GUI i wersjonowania danych. Najważniejszy następny krok (zgodnie z Etapem 1 specyfikacji): **ujednolicenie kontraktu
Manifest/Signal i wersjonowanie strategii/parametrów**, bez przepisywania istniejących modułów.

**Żadne pliki projektu nie zostały zmodyfikowane w ramach tego audytu poza dodaniem tego raportu.**
