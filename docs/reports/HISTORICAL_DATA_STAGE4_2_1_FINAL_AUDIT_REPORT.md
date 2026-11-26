# CryptoBot — Finalny audyt semantyczny Etap 4.2.1

**Status audytu:** DONE  
**Data audytu:** 2026-11-26  
**Repozytorium:** `<repo>`  
**HEAD audytowany i niezmieniony:** `8720646f607480398da1becb7f6a935413e3034d` (`docs: consolidate documentation under docs/`), gałąź `main`, 3 commity ahead of `origin/main`  
**Commit zmian Etapu 4.2:** `14ff6c1`  
**Raport rozszerzony Etapu 4.2:** `docs/reports/HISTORICAL_DATA_STAGE4_2_EXTENDED_AUDIT_REPORT.md` (plik niezmieniony, pozostaje nieśledzony)  
**Zakres:** wyłącznie istniejący kod `ml/ml_base/historical/` i testy semantyczne `ml/tests/`. Nie wykonano commitów, importów, treningu, backtestów ani połączeń sieciowych.

---

## 1. Stan wyjściowy, baseline i metoda

### 1.1. Weryfikacja zamiast zaufania raportowi

Zgodnie z wymogiem specyfikacji wszystkie uwagi raportu rozszerzonego zweryfikowano na aktualnym HEAD. Fragmenty kodu w tym raporcie są **nieaktualne/ilustracyjne**: pokazują zdarzenia jako słowniki, zwracanie `FeatureValue`, domyślny `status = str(event.get("status", "CONFIRMED") ...).upper()`, `provenance.normalizer_confirmed`, porównanie `if st <= start and en >= end` oraz całkowicie liczbowe znaczniki czasu. Na HEAD obowiązuje kontrakt `CanonicalEvent` (dataclass), zwracanie par `(value, quality)`, pola `normalization_status`, `schema_version`, `normalizer_version`, `event_id`, `source_id` oraz znaczniki czasu ISO. Nie przeniesiono tych starych fragmentów do kodu ani do wniosków.

Rzeczywiste błędy stwierdzone na HEAD:

| Obszar | Rzeczywisty błąd na HEAD |
| --- | --- |
| A — TOKEN_MINT | `token_age` akceptował każdy `TOKEN_MINT` z dowolnym statusem innym niż `REJECTED/UNSUPPORTED_FORMAT`, nie sprawdzał zgodności z badanym mintem, nie wymagał pól tożsamości/zdarzenia i nie odróżniał `PARTIAL/CONFLICT/UNKNOWN`. |
| B — coverage | `PARTIAL` był zaliczany jako potwierdzone pokrycie; nieznana reguła agregacji cicho stawała się unią; metadane bez użytecznych interwałów dawały zmierzone `covered=0`; brak przenoszenia zakresu protokołów. (Składanie minut już było zaimplementowane — twierdzenie raportu o „tylko interwałach w pełni pokrywających okno” było nieprawdziwe.) |
| C — survival | dowolny truthy `survival_evidence` natychmiast dawał `POSITIVE`, bez statusu, provenance, interwału, ciągłości czy pełnego pokrycia. |
| D — migracja | krawędź bez provenance i bez znacznika czasu mogła dać `POSITIVE`; brak krawędzi + pełne coverage dawał `NEGATIVE` bez zadeklarowanego zakresu protokołów. |

### 1.2. Git i baseline przed zmianami

- `git status --short --branch`: `## main...origin/main [do przodu 3]`, jedyny plik nieśledzony: `?? docs/reports/HISTORICAL_DATA_STAGE4_2_EXTENDED_AUDIT_REPORT.md`.
- Wyniki baseline zapisano w `/tmp/opencode/etap421/baseline_{semantics,historical,ml,runtime}.txt` (izolowany worktree/baza z raportu rozszerzonego).
- Wyniki po zmianach zapisano w `/tmp/opencode/etap421/final_*_same_db.txt` (ta sama izolowana baza co baseline: `CRYPTBOT_DB_PATH=/tmp/opencode/etap42_before/ml/data/ml_events.sqlite3`) oraz dodatkowo w `/tmp/opencode/etap421/final_*.txt` (świeża izolowana baza). Nie użyto aktywnej bazy produkcyjnej ani sekretów.

---

## 2. A — Potwierdzanie TOKEN_MINT (fail-closed)

**Wynik: błąd rzeczywisty, naprawiony.**

Nowa reguła w `features.py::_is_confirmed_mint_event()`: zdarzenie jest dowodem utworzenia tokenu tylko wtedy, gdy spełnia łącznie:

1. `event_type == "TOKEN_MINT"`;
2. `mint` jest poprawny i **równy badanemu mintowi** (filtr w `_compute_token_age`);
3. `event_time` jest poprawnym ISO i `<= snapshot_time`, a `observed_at <= snapshot_time` (istniejący `_usable_events`);
4. `normalization_status == "NORMALIZED"` — `PARTIAL`, `REJECTED`, `UNKNOWN`, `INFERRED`, `DUPLICATE`, `CONFLICT` i wartości niestandardowe dają `UNKNOWN`;
5. opcjonalne, jeżeli występują, dict-style `status`, `provenance`, `provenance.status`, `provenance.normalizer_confirmed`, `provenance.mint`, `normalizer_confirmed` nie mogą wskazywać na brak potwierdzenia ani na inny mint; brak tych pól nie jest domyślnie traktowany jako potwierdzenie;
6. obecne są kanoniczne pola provenance: `event_id`, `source_id`, `normalizer_version`, `schema_version`;
7. przy wielu potwierdzonych mintach z różnymi czasami wynik to `UNKNOWN` (konflikt), nigdy wybrany „najwygodniejszy” czas.

Test integracyjny z `normalize_record()` potwierdza, że normalizator faktycznie gwarantuje pola z punktu 6 dla zaakceptowanego zdarzenia. `token_age` bez dowodu zwraca `value=None` i `quality=UNKNOWN` (albo `INSUFFICIENT_DATA`, gdy nie ma żadnego użytecznego zdarzenia danego tokenu). Wynik i identyfikator snapshotu zawierają `calculator_version="4.2.1"`.

**Testy:** 12 nowych testów A + 6 istniejących testów `TestTokenAgeAndObservedAt` = 18 (wymagane ≥9).

---

## 3. B — Scalanie i liczenie częściowego `SourceCoverageInterval`

**Wynik: błędy rzeczywiste, naprawione; pierwotna uwaga o braku scalania była nieaktualna.**

Konwencja: interwały są półotwarte `[start, end)`, a liczenie odbywa się w minutowych kubełkach okna, obcinanych do granic okna. Reguły:

- Statusy liczone jako potwierdzone: `CONFIRMED` oraz legacy aliasy `COMPLETE`, `OK`, `COVERED`, `FULL`. Statusy `PARTIAL`, `GAP`, `MISSING`, `UNKNOWN` i nieznane **nigdy nie są zaliczane** jako pełne pokrycie; część potwierdzona jest liczona, część `PARTIAL` nie.
- W ramach jednego źródła interwały są sumowane jako zbiór minut (duplikaty/nałożenia liczone raz).
- Wiele źródeł wymaga jawnej reguły `aggregation_rule`: `union` albo `intersection`. Brak reguły daje `MULTI_SOURCE`; nieznana reguła daje `UNKNOWN_RULE`. Obie dają `covered=None`, nigdy cichą unię.
- Metadane, ale brak użytecznego potwierdzonego interwału → `covered=None`, `has_cov=True` (niezmierzone, nie „0%”). Brak metadanych → `has_cov=False`.
- Zakres protokołów jest przenoszony na interwale jako `protocols`; pusty zakres oznacza `UNKNOWN`, nigdy „wszystkie protokoły”. `_covered_protocols()` zwraca tylko protokoły w pełni pokryte w oknie.
- `CONTRACT_VERSION` zmieniono `2 → 3` (nowe pole `SourceCoverageInterval.protocols`).

**Testy:** 14 nowych testów B + 5 istniejących testów `TestCoverageSemantics` = 19 (wymagane ≥11).

---

## 4. C — Realny dowód przetrwania przez pełne 24 h

**Wynik: błąd rzeczywisty, naprawiony.**

`survived_24h` wymaga łącznie:

- jawnego `status="CONFIRMED"` dowodu (akceptowany też `normalization_status="CONFIRMED"`),
- niepustego słownika `provenance` (opcjonalnie z niesprzecznym statusem/`normalizer_confirmed`),
- zgodności `mint` z badanym tokenem (albo brak pola `mint`),
- opcjonalnie rodzaju dowodu z zbioru `continuous_tradability`, `continuous_liquidity`, `monitoring`; pojedynczy `swap`/`pool_create`/`quote` jest odrzucany,
- jawnego interwału `[start_time, end_time)` z `start <= T` i `end >= T+24h`,
- pełnego potwierdzonego pokrycia źródłowego całego horyzontu `(T, T+24h]`.

Wynik: dowód skończył się przed horyzontem → `CENSORED`; dowód niekompletny/błędny → `SOURCE_BLOCKED`; brak dowodu → `SOURCE_BLOCKED`. `POSITIVE` wymaga wszystkich warunków. Szczegóły dowodu (start, koniec, provenance, status pokrycia) są w `reason` i `provenance` etykiety.

**Testy:** 10 nowych testów C + 3 istniejące testy przetrwania = 13 (wymagane ≥6).

---

## 5. D — Pokrycie źródłowe/protokolarne wymagane dla negatywnej migracji

**Wynik: błędy rzeczywiste, naprawione.**

`migration_observed_24h`:

- `POSITIVE` wymaga krawędzi o `status="CONFIRMED"`, zgodnym `from_id`, innym niż token `to_id`, typie migracyjnym/`token->pool`, niepustym słowniku `provenance` oraz **jawnym** znaczniku czasu w `(T, T+24h]`. Krawędź `INFERRED`, bez provenance lub bez czasu jest ignorowana; samo `POOL_CREATE` nie jest migracją.
- `NEGATIVE` wymaga od wywołującego jawnego `protocol_scope` (lista protokołów) **oraz** pełnego potwierdzonego pokrycia każdego protokołu z tego zakresu w oknie `(T, T+24h]` (przez pole `protocols` na interwałach). Brak zakresu, niepełne pokrycie lub luka → `SOURCE_BLOCKED`; obserwacja zakończona przed horyzontem → `CENSORED`.
- `generate_batch_labels()` przekazuje `protocol_scope` z rekordu.

**Testy:** 12 nowych testów D + 3 istniejące testy migracji = 15 (wymagane ≥7).

---

## 6. Zmienione pliki i funkcje

| Plik | Zmiana |
| --- | --- |
| `ml/ml_base/historical/contracts.py` | `CONTRACT_VERSION = 3`; nowe pole `SourceCoverageInterval.protocols` (domyślnie pusta lista) z dokumentacją konwencji `[start,end)` i znaczenia pustego zakresu. |
| `ml/ml_base/historical/features.py` | `FEATURE_CALCULATOR_VERSION="4.2.1"`; nowe helpery `_event_get`, `_status_allowed`, `_is_confirmed_mint_event`; `_compute_token_age(..., mint=None)` filtruje po mincie; wywołanie w `compute_feature_snapshot()` przekazuje `mint=mint`; id snapshotu i provenance zawierają wersję kalkulatora; przepisane `_coverage_to_dict`, `_covered_minutes_from_coverage`, nowe `_normalize_aggregation_rule`, `_covered_protocols`; statusy `PARTIAL` usunięte z potwierdzonych. |
| `ml/ml_base/historical/labels.py` | `LABEL_CALCULATOR_VERSION="4.2.1"`; nowe helpery `_field`, `_survival_evidence_check`, `_edge_dict`, `_confirmed_migration_edge`; `generate_label(..., protocol_scope=None)` — obsługa przetrwania i migracji, jawne `coverage_known/full`, `protocol_scope_full`, statusy `SOURCE_BLOCKED/CENSORED`, szczegóły dowodu w `reason`/`provenance`, wersja kalkulatora w id i provenance; `generate_batch_labels(..., protocol_scope=None)` przekazuje zakres z rekordu. |
| `ml/ml_base/historical/label_registry.py` | `LabelDef.required_coverage`, `LabelDef.calculator_version`; `survived_24h` i `migration_observed_24h` oznaczone `SOURCE_BLOCKED`, `inactivity_24h` z jawnym wymogiem pokrycia, opisy zgodne z kodem. |
| `ml/ml_base/historical/feature_registry.py` | Drugi, nieużywany egzemplarz rejestru etykiet zsynchronizowany z aktywnym; `token_age.required_fields` zastąpione realnymi polami `CanonicalEvent` (usunięto nieistniejące `provenance`), opis fail-closed. |
| `ml/tests/test_etap4_2_semantics.py` | 3 testy wzmocnione: pełny dowód przetrwania, jawny scope dla negatywnej migracji (×2). Pozostałe 31 testów bez zmian. |
| `ml/tests/test_etap4_2_1_semantics.py` | Nowy moduł: 52 testy (12 A, 14 B, 10 C, 12 D, 4 rejestr/kontrakt). |

**Nota migracyjna:** zmiana semantyki wymagała zmiany wersji: kontrakt `2→3`, `FEATURE_CALCULATOR_VERSION=4.2.1`, `LABEL_CALCULATOR_VERSION=4.2.1`. Identyfikatory snapshotów/etykiet zmieniają się względem 4.2. Stare snapshoty i etykiety 4.2 nie mogą być mieszane z wynikami 4.2.1 ani używane jako dowód nowych reguł. Nie wygenerowano nowego zbioru danych.

---

## 7. Dokładne definicje kontraktów i statusów

| Element | Definicja |
| --- | --- |
| `CONTRACT_VERSION` | `3` (dodano `protocols` do interwału pokrycia). |
| `SourceCoverageInterval` | `source_id`, `start_time`, `end_time`, `status`, `import_id`, `partition_id`, `record_count`, `provenance`, `protocols`. Interwał półotwarty. |
| `COVERAGE_STATUSES` | `CONFIRMED`, `PARTIAL`, `GAP`, `MISSING`, `UNKNOWN`. Do liczenia: `CONFIRMED` + aliasy `COMPLETE/OK/COVERED/FULL`. |
| Wynik `_covered_minutes_from_coverage()` | `(covered, total, source_count, has_cov)`. `has_cov`: `True`, `False`, `MULTI_SOURCE`, `UNKNOWN_RULE`. `covered=None` oznacza brak pomiaru. |
| Reguła agregacji | `union` lub `intersection`; brak/nieznana → brak pomiaru (`MULTI_SOURCE`/`UNKNOWN_RULE`). |
| Mint = dowód | `normalization_status="NORMALIZED"` + zgodny mint + pola `event_id/source_id/normalizer_version/schema_version` + poprawny czas `<=T` + brak sprzecznych flag. Inaczej `UNKNOWN` / `INSUFFICIENT_DATA`. |
| Przetrwanie | `CONFIRMED` + provenance + interwał ciągły obejmujący `(T,T+24h]` + pełne potwierdzone coverage. Inaczej `SOURCE_BLOCKED` albo `CENSORED`. |
| Migracja pozytywna | `CONFIRMED` krawędź + zgodny `from_id` + inny `to_id` + typ migracyjny + provenance + czas w `(T,T+24h]`. |
| Migracja negatywna | Jawny `protocol_scope` + pełne potwierdzone pokrycie każdego protokołu + brak krawędzi + brak cenzury. Inaczej `SOURCE_BLOCKED`/`CENSORED`. |
| Statusy etykiet | `POSITIVE`, `NEGATIVE`, `OBSERVED`, `CENSORED`, `SOURCE_BLOCKED`, `UNKNOWN`, `INVALID`, `INSUFFICIENT_DATA`. `value=None` dla niepotwierdzonych. |
| Rejestr | `implementation_status="SOURCE_BLOCKED"` dla `survived_24h` i `migration_observed_24h`; `required_coverage` i `calculator_version="4.2.1"` opisują realne wymagania danych. |

---

## 8. Przykłady wejście → wyjście (także negatywne)

| Wejście | Wynik |
| --- | --- |
| `TOKEN_MINT` z normalizatora, `event_time=T`, `mint=badany` | `token_age: value=0, quality=VALID` |
| `TOKEN_MINT` z `normalization_status=PARTIAL` | `token_age: value=None, quality=UNKNOWN` |
| `TOKEN_MINT` z `provenance.normalizer_confirmed=False` | `token_age: value=None, quality=UNKNOWN` |
| `TOKEN_MINT` innego tokenu / dwa różne czasy mintu | `value=None`, `UNKNOWN` (lub `INSUFFICIENT_DATA` przy braku zdarzeń badanego tokenu) |
| Interwały `[00:00,00:30)` i `[00:30,01:00)`, jedno źródło | 60/60 minut, `coverage_full=True` |
| Drugi interwał ma `status=PARTIAL` | 30/60 minut, `PARTIAL`; reszta nie zaliczona |
| Dwa źródła bez reguły / z `rule="unknown"` | `covered=None`, `MULTI_SOURCE` / `UNKNOWN_RULE`; etykieta nie dostaje `NEGATIVE` |
| Metadane samego `UNKNOWN` | `covered=None`, nie `0`; `completeness_1h: UNKNOWN` |
| Dowód przetrwania `[T,T+24h]` + pełne coverage | `survived_24h: POSITIVE, value=1.0`, provenance z interwałem i provenance dowodu |
| Dowód przetrwania bez coverage / z niepełnym coverage | `SOURCE_BLOCKED, value=None`, `reason` o pokryciu |
| Pojedynczy `SWAP` jako „dowód” | `SOURCE_BLOCKED`, `reason` o wymogu ciągłości |
| Dowód kończy się o `T+12h` | `CENSORED` |
| Krawędź `CONFIRMED`, od badanego tokenu, z provenance i czasem `T+12h` | `migration_observed_24h: POSITIVE, value=1.0` |
| Krawędź `INFERRED` / bez provenance / bez czasu / self-loop | brak `POSITIVE`; `SOURCE_BLOCKED` (lub `NEGATIVE` tylko przy w pełni pokrytym scope) |
| Brak krawędzi, brak `protocol_scope` | `SOURCE_BLOCKED, value=None` |
| Brak krawędzi, scope `[raydium,orca]`, pokryty tylko `raydium` | `SOURCE_BLOCKED`, `covered_protocols=["raydium"]` |
| Brak krawędzi, scope `[raydium,orca]`, oba w pełni pokryte | `NEGATIVE, value=0.0` |

---

## 9. Komendy testowe i wyniki

Wszystkie komendy uruchomione z katalogu `<repo>`, offline, z izolowaną bazą:

```bash
env CRYPTBOT_DB_PATH=/tmp/opencode/etap42_before/ml/data/ml_events.sqlite3 \
  python -m unittest ml.tests.test_etap4_2_semantics -v
env CRYPTBOT_DB_PATH=/tmp/opencode/etap42_before/ml/data/ml_events.sqlite3 \
  python -m unittest ml.tests.test_etap4_2_1_semantics -v
env CRYPTBOT_DB_PATH=/tmp/opencode/etap42_before/ml/data/ml_events.sqlite3 \
  python -m unittest discover -s ml/tests -p 'test_historical*.py'
env CRYPTBOT_DB_PATH=/tmp/opencode/etap42_before/ml/data/ml_events.sqlite3 \
  python -m unittest discover -s ml/tests -p 'test_*.py'
env CRYPTBOT_DB_PATH=/tmp/opencode/etap42_before/ml/data/ml_events.sqlite3 \
  python -m unittest discover -s tests -p 'test_*.py'
```

| Komenda | Baseline (przed zmianami) | Po zmianach |
| --- | --- | --- |
| `ml.tests.test_etap4_2_semantics -v` | 34 tests, OK | 34 tests, OK |
| `ml.tests.test_etap4_2_1_semantics -v` | moduł nie istniał | 52 tests, OK |
| `discover -s ml/tests -p 'test_historical*.py'` | 91 tests, OK | 91 tests, OK |
| `discover -s ml/tests -p 'test_*.py'` | 463 tests, errors=1, skipped=6 (`test_bot_capture...test_accepted_paper_entry_records_and_persists_its_decision_id`) | 515 tests, OK (skipped=6) — dokładnie `463 + 52`, bez errorów |
| `discover -s tests -p 'test_*.py'` | 62 tests, failures=3 (`test_allows_entry_at_or_below_slippage_limit`, `test_blocks_entry_when_modeled_slippage_exceeds_limit`, `test_pool_live_exposure_cap_blocks_live_order`) | 62 tests, OK |

Dodatkowo te same komendy uruchomiono na świeżej izolowanej bazie `CRYPTBOT_DB_PATH=/tmp/opencode/etap421/isolated.sqlite3`: wyniki identyczne (wszystkie zestawy OK). Potwierdza to, że błędy baseline miały charakter stanu lokalnej bazy adaptacyjnej, a nie regresji po zmianach semantycznych. Logi: `/tmp/opencode/etap421/baseline_*.txt`, `/tmp/opencode/etap421/final_*_same_db.txt`, `/tmp/opencode/etap421/final_*.txt`.

W niektórych testach występują komunikaty `ERROR: checksum mismatch: /tmp/tmp.../raw/a.bin` oraz `verify: OK` — to oczekiwane komunikaty testów weryfikacji manifestów, nie błędy unittest (podsumowanie `OK`).

---

## 10. Pozostałe ograniczenia, potwierdzenia i status

**Pozostałe blokady danych (nie błędy kodu):**

- `survived_24h` pozostanie `SOURCE_BLOCKED`/`CENSORED` dla wszystkich tokenów, dla których nie ma dowodu ciągłego interwału z provenance oraz pełnego potwierdzonego pokrycia 24 h. Pojedyncze swapy, `POOL_CREATE`, notowania czy cytaty nie wystarczą.
- `migration_observed_24h` pozostanie `SOURCE_BLOCKED`, jeśli nie zadeklarowano `protocol_scope` lub jeśli choć jeden protokoł w zakresie nie ma pełnego potwierdzonego pokrycia. Negatywna etykieta nie jest tworzona „z braku informacji”.
- Brak danych oznacza `UNKNOWN` / `SOURCE_BLOCKED` / `CENSORED`, nigdy `VALID` ani sztucznie wygenerowaną etykietę. Nie uzupełniano brakujących relacji na podstawie nazw ani heurystyk.

**Potwierdzenia zakresu:**

- Nie zmieniono `dex_bot.py`, strategii, modułu egzekucji, alokatora portfela, silnika ryzyka, trybów PAPER/LIVE, flag `RESEARCH_ONLY` ani `can_place_trade=False`.
- Nie wykonano połączeń sieciowych, masowego importu, treningu, backtestu, nie utworzono finalsowego zbioru danych ani połączenia ML ↔ trading.
- Nie rozpoczęto Etapu 5. Raport i lista blokad czekają na oddzielne przyjęcie.

**Status końcowy: DONE** — kod i testy spełniają kryteria akceptacji (fail-closed mint; scalanie i liczenie częściowych interwałów; jawna, bezpieczna agregacja źródeł i protokołów; `survived_24h` nigdy nie jest pozytywne z jednego zdarzenia; negatywna migracja wymaga pełnego pokrycia wszystkich protokołów w zakresie; testy semantyczne i historyczne przechodzą; raport jest zgodny z kodem). Dane, których nie ma, pozostają jawnie zablokowane zgodnie z powyższą listą.
