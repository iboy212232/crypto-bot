# CryptoBot — Rozszerzony raport audytowy Etapu 4.2

**Status audytu:** DONE  
**Data audytu:** 2026-11-26  
**Repozytorium:** `<repo>`  
**HEAD audytowany:** `8720646` (`docs: consolidate documentation under docs/`)  
**Commit zmian Etapu 4.2:** `14ff6c1` (`fix(historical): enforce ETAP4.2 semantic contracts`)  
**Commit przed Etapem 4.2 (baseline):** `5a3e4b2` (`fix(historical): repair ETAP4.1 features, labels and CLI`)  
**Raport podstawowy:** `docs/reports/HISTORICAL_DATA_STAGE4_2_REPAIR_REPORT.md`

Niniejszy dokument jest rozszerzeniem raportu Etapu 4.2. Zawiera nie tylko opis zmian, ale również fragmenty kluczowych funkcji przed i po naprawie, szczegółowe wyniki testów oraz odrębną analizę błędów `test_bot_capture.py` i `test_entry_slippage.py` z porównaniem do wersji sprzed Etapu 4.2.

---

## 1. Zakres i metoda audytu

### 1.1. Co było badane

- pakiet `ml/ml_base/historical/` (`contracts.py`, `features.py`, `labels.py`, `cli.py`, rejestry),
- testy historyczne i nowe testy semantyczne `ml/tests/test_etap4_2_semantics.py`,
- pełny zestaw testów ML oraz testy runtime w katalogu głównym,
- różnica kodu pomiędzy `5a3e4b2` a `8720646`,
- stan lokalnej bazy zdarzeń `ml/data/ml_events.sqlite3` jako potencjalne źródło błędów testów niezwiązanych z Etapem 4.2.

### 1.2. Metoda

1. Utworzono odizolowany worktree baseline:

   ```bash
   git worktree add --detach /tmp/opencode/etap42_before 5a3e4b2
   cp <repo>/.env /tmp/opencode/etap42_before/.env
   ```

2. Uruchomiono te same testy na HEAD i na baseline.
3. Dla błędów testów runtime/ML wykonano dodatkową próbę z czystą bazą z baseline:

   ```bash
   CRYPTBOT_DB_PATH=/tmp/opencode/etap42_before/ml/data/ml_events.sqlite3 \
     python -m unittest ...
   ```

4. Porównano kod źródłowy odpowiednich funkcji w obu wersjach.
5. Nie modyfikowano surowych danych, bazy produkcyjnej ani artefaktów testowych poza nowym raportem.

### 1.3. Wersje i kontrakty

| Element | Wersja |
|---|---|
| `CONTRACT_VERSION` | `2` |
| `CALCULATOR_VERSION` (features) | `features_4_2` |
| `LABEL_CALCULATOR_VERSION` | `labels_4_2` |
| Nowy kontrakt | `SourceCoverageInterval` |

---

## 2. Zmodyfikowane i dodane pliki

Różnica `5a3e4b2..8720646` w zakresie kodu historycznego:

| Plik | Charakter zmiany |
|---|---|
| `ml/ml_base/historical/contracts.py` | Dodano `SourceCoverageInterval`, `COVERAGE_STATUSES`, `validate()`, zwiększono `CONTRACT_VERSION` do `2` |
| `ml/ml_base/historical/features.py` | `token_age` wyłącznie z potwierdzonego `TOKEN_MINT`; `observed_at` PIT; completeness z metadanych pokrycia; `active_pools_count` z potwierdzonych lifecycle edges |
| `ml/ml_base/historical/labels.py` | Status `SOURCE_BLOCKED`; dowody survival/inactivity/migration; chronologiczny drawdown; obsługa niejednoznacznego target/stop; weryfikacja wymaganych cech |
| `ml/ml_base/historical/feature_registry.py` | Dodano `completeness_24h`, `missing_intervals_24h`, opisy i statusy implementacji |
| `ml/ml_base/historical/label_registry.py` | Zaktualizowano statusy implementacji i definicje drawdown |
| `ml/ml_base/historical/cli.py` | Filtr dat, `max_records`, resume, checkpoints, atomowy zapis, dry-run |
| `ml/tests/test_historical_features.py` | Dostosowanie asercji do nowej semantyki |
| `ml/tests/test_historical_labels.py` | Dopuszczenie `SOURCE_BLOCKED`/`CENSORED` w odpowiednich testach |
| `ml/tests/test_etap4_2_semantics.py` | Nowy plik: 34 testy semantyczne i CLI |
| `docs/reports/HISTORICAL_DATA_STAGE4_2_REPAIR_REPORT.md` | Raport Etapu 4.2 |
| `docs/reports/HISTORICAL_DATA_STAGE4_2_EXTENDED_AUDIT_REPORT.md` | **Ten raport** |

**Poza zakresem:** `dex_bot.py`, `execution/`, `portfolio_allocator.py`, `risk_engine.py`, konfiguracja PAPER/LIVE. `git diff --name-only 5a3e4b2..HEAD` nie wykazuje zmian w tych plikach.

---

## 3. Fragmenty najważniejszych funkcji — przed i po

### 3.1. `token_age` — koniec zgadywania z pierwszego eventu

**Przed (5a3e4b2, `features.py`):**

```python
def _compute_token_age(token, t, now_ts, first_ts, **kwargs):
    if first_ts is None:
        return FeatureValue(... status=STATUS_UNKNOWN ...)
    age = float(t - first_ts)
    ...
```

Pierwszy dostępny event był traktowany jako początek życia tokena.

**Po (HEAD, `features.py`):**

```python
def _is_confirmed_mint_event(event):
    """Only a normalized TOKEN_MINT with confirmed provenance proves creation."""
    if not isinstance(event, dict):
        return False
    if str(event.get("event_type", "")).upper() != "TOKEN_MINT":
        return False
    status = str(event.get("status", "CONFIRMED") or "CONFIRMED").upper()
    if status not in {"CONFIRMED", "VALID", "OK"}:
        return False
    prov = event.get("provenance")
    if isinstance(prov, dict):
        pstatus = str(prov.get("status", "") or "").upper()
        if pstatus and pstatus not in {"CONFIRMED", "VALID", "OK"}:
            return False
        if prov.get("normalizer_confirmed") is False:
            return False
    return True


def _compute_token_age(token, t, now_ts, first_ts, **kwargs):
    events = kwargs.get("events") or []
    mints = [
        e for e in _usable_events(events, now_ts)
        if _is_confirmed_mint_event(e)
    ]
    mint_times = {
        int(e["event_time"])
        for e in mints
        if str(e.get("mint", token)).lower() == str(token).lower()
        and _parse_timestamp(e.get("event_time")) is not None
    }
    if len(mint_times) == 1:
        ts = mint_times.pop()
        return FeatureValue(
            name="token_age",
            value=float(max(0, t - ts)),
            status=STATUS_VALID,
            source="historical_events",
            formula="snapshot_time - confirmed_token_mint_time",
            provenance={"event_type": "TOKEN_MINT", "event_time": ts},
        )
    return FeatureValue(
        name="token_age",
        value=None,
        status=STATUS_UNKNOWN,
        source="historical_events",
        formula="unconfirmed_creation_time",
        provenance={"reason": "no_confirmed_token_mint" if not mint_times else "conflicting_mint_times"},
    )
```

Efekt: brak mintu → `UNKNOWN` i `value=null`; konflikt czasów mintu → `UNKNOWN`; mint po snapshotcie jest odrzucany przez `_usable_events`.

### 3.2. Point-in-time i `observed_at`

**Przed:** filtrowanie wyłącznie wg `event_time <= T`.

**Po (`features.py` i `labels.py`):**

```python
def _usable_events(events, snapshot_time):
    out = []
    for e in events or []:
        et = _parse_timestamp(e.get("event_time"))
        if et is None or et > snapshot_time:
            continue
        observed = _parse_timestamp(e.get("observed_at"))
        if observed is not None and observed > snapshot_time:
            continue
        out.append(e)
    return out
```

W etykietach rozdzielono bazę i przyszłość:

```python
base_events = _usable_events(all_events, T)
future_events = [
    e for e in _usable_events(all_events, horizon_end)
    if (_parse_timestamp(e.get("event_time")) or -1) > T
]
```

`ingested_at` nie jest używany jako zamiennik `event_time` ani `observed_at`.

### 3.3. Completeness z pokrycia źródła

**Przed (5a3e4b2):**

```python
minutes = {dt.minute for e in events_in_window}
covered = len(minutes)
percent = 100.0 * covered / window_minutes
```

Brak eventów = brak danych; duża liczba eventów w jednej minucie nie zmieniała wyniku, ale nadal nie było dowodu pokrycia.

**Po (`features.py`):**

```python
def _coverage_confirmed(coverage, start, end, source_id=None):
    out = []
    for iv in coverage or []:
        if isinstance(iv, SourceCoverageInterval):
            st, en, sid, status = iv.start_time, iv.end_time, iv.source_id, iv.status
        else:
            ...
        if source_id and sid != source_id:
            continue
        if str(status).upper() not in {"CONFIRMED", "COMPLETE", "VALID"}:
            continue
        if st <= start and en >= end:
            out.append(iv)
    return out


def _compute_completeness(metric, token, t, now_ts, **kwargs):
    start, end = _window_bounds(metric, t)
    coverage = _collect_coverage(kwargs)
    source_ids = sorted({...})
    if len(source_ids) > 1 and not kwargs.get("aggregation_rule"):
        return FeatureValue(... status=STATUS_UNKNOWN,
                            provenance={"reason": "multiple_sources_without_aggregation_rule"})
    confirmed = _coverage_confirmed(coverage, start, end, source_ids[0] if source_ids else None)
    if not confirmed:
        return FeatureValue(... status=STATUS_UNKNOWN,
                            provenance={"reason": "no_confirmed_source_coverage"})
    minutes = _covered_minutes_from_coverage(confirmed, start, end)
    pct = 100.0 * minutes / window_minutes
    return FeatureValue(value=pct,
                        status=STATUS_VALID if pct >= 100 else STATUS_PARTIAL,
                        source="source_coverage",
                        provenance={"source_ids": source_ids, "intervals": [...]})
```

`missing_intervals_24h` zwraca `UNKNOWN`, jeśli brak potwierdzonego pokrycia; inaczej liczy brakujące minuty wyłącznie z metadanych.

### 3.4. Survival / inactivity / migration

**Przed (`labels.py`):**

```python
if label_name == "survived_24h" and coverage_full:
    return VALID_POSITIVE
if label_name == "inactivity_24h" and not future_events:
    return VALID_POSITIVE
if label_name == "migration_observed_24h" and any(POOL_CREATE ...):
    return VALID_POSITIVE
```

**Po (`labels.py`):**

```python
if label_name == "survived_24h":
    if survival_evidence:
        status = LABEL_VALID_POSITIVE if evidence_in_horizon else LABEL_CENSORED
    else:
        status = LABEL_SOURCE_BLOCKED
    ...

if label_name == "inactivity_24h":
    if not coverage_known:
        status = LABEL_SOURCE_BLOCKED
    elif not coverage_full:
        status = LABEL_CENSORED
    elif future_events:
        status = LABEL_VALID_NEGATIVE
    else:
        status = LABEL_VALID_POSITIVE  # tylko przy pełnym, potwierdzonym pokryciu

if label_name == "migration_observed_24h":
    confirmed_edges = [
        e for e in edges
        if str(e.get("status", "")).upper() == "CONFIRMED"
        and str(e.get("from_token", e.get("from_id", ""))).lower() == mint.lower()
        and _parse_timestamp(e.get("timestamp")) is not None
        and T < _parse_timestamp(e["timestamp"]) <= horizon_end
    ]
    if confirmed_edges:
        status = LABEL_VALID_POSITIVE
    elif coverage_full:
        status = LABEL_VALID_NEGATIVE
    else:
        status = LABEL_SOURCE_BLOCKED
```

`POOL_CREATE` bez `CONFIRMED` lifecycle edge nie daje pozytywnej etykiety migracji. `INFERRED` nie jest traktowane jako `CONFIRMED`.

### 3.5. Drawdown chronologiczny

**Przed:** `(max_price - min_price) / max_price` — błędne, gdy minimum poprzedza maksimum.

**Po (`labels.py`):**

```python
prices = sorted(
    [(ts, price) for ts, price in future_prices if T < ts <= horizon_end],
    key=lambda x: x[0],
)
if len(prices) < 2 or not base_price_ok:
    return LABEL_INSUFFICIENT_DATA / LABEL_CENSORED
peak = base_price
worst = 0.0
for _, p in prices:
    peak = max(peak, p)
    worst = max(worst, (peak - p) / peak)
# wynik jako dodatni procent: worst * 100
```

Dodano też `_ambiguous_target_stop()` — gdy target i stop są w tej samej nierozróżnialnej chwili lub nie można ustalić kolejności, wynik to `UNKNOWN`.

### 3.6. CLI — zakres dat, limity, resume

**Przed:** flagi `--from`, `--to`, `--max-records`, `--resume` były częściowo deklarowane, ale nie wpływały rzeczywiście na przetwarzanie.

**Po (`cli.py`):**

```python
def _validate_date_range(date_from, date_to):
    f = _parse_timestamp(date_from)
    t = _parse_timestamp(date_to)
    if f is None or t is None:
        raise ValueError("invalid --from/--to timestamp")
    if f > t:
        raise ValueError("--from must be <= --to")
    return f, t

# features --build
selected = [r for r in records if f <= snapshot_time(r) <= t]
selected = selected[:max_records]
checkpoint = {... "input_checksum": sha256(input_file), "date_from": date_from, "date_to": date_to}
if resume and not _checkpoint_matches(checkpoint, digest):
    raise ValueError("checkpoint does not match input/manifest")
if not dry_run:
    tmp = outfile + ".tmp"
    write(tmp, payload); os.replace(tmp, outfile)
```

Osobne checkpoints: `feature_checkpoint.json` i `label_checkpoint.json`. `--dry-run` nie tworzy katalogów ani plików.

### 3.7. Nowy kontrakt `SourceCoverageInterval`

**`contracts.py`:**

```python
CONTRACT_VERSION = 2

@dataclass
class SourceCoverageInterval:
    source_id: str
    start_time: int
    end_time: int
    status: str                 # CONFIRMED | PARTIAL | GAP | UNKNOWN
    import_id: str
    partition_id: str | None = None
    record_count: int | None = None
    provenance: dict = field(default_factory=dict)

    def to_dict(self): ...
    def validate(self): ...
```

---

## 4. Definicje semantyczne (zgodne z kodem)

| Pojęcie | Definicja |
|---|---|
| `token_age` | `snapshot_time - confirmed TOKEN_MINT event_time`, wyłącznie gdy normalizer i provenance potwierdzają utworzenie danego mintu. Brak/konflikt → `UNKNOWN`, `value=null`. |
| `time_since_first_observed` | `snapshot_time - earliest reliable event_time` w zbiorze; nie jest to czas utworzenia tokena. |
| `completeness_24h` | Procent minut w `[T-24h, T]` potwierdzonych przez `SourceCoverageInterval` ze statusem `CONFIRMED`. Brak metadanych → `UNKNOWN`. Częściowe → `PARTIAL`. |
| `missing_intervals_24h` | Minuty w oknie bez potwierdzonego pokrycia; `UNKNOWN` gdy brak dowodu pokrycia. |
| point-in-time | Zdarzenie użyte w snapshotcie musi mieć `event_time <= T` oraz, jeśli dotyczy, `observed_at <= T`. `ingested_at` nie jest używany. |
| `survived_24h` | `VALID_POSITIVE` wyłącznie przy dostarczonym `survival_evidence` w horyzoncie; brak dowodu → `SOURCE_BLOCKED`; wcześniejsze zakończenie → `CENSORED`. |
| `inactivity_24h` | `VALID_POSITIVE` tylko przy pełnym, potwierdzonym pokryciu i braku zdarzeń; częściowe → `CENSORED`; nieznane → `SOURCE_BLOCKED`. |
| `migration_observed_24h` | Wymaga `CONFIRMED` lifecycle edge z `from_id == mint` i timestampem w `(T, T+24h]`; `POOL_CREATE` samodzielnie nie wystarcza. |
| drawdown | Maksymalny spadek od wcześniejszego running peak do późniejszej ceny, w porządku chronologicznym, zwracany jako dodatni procent. |
| `max_return` / progi | Cena bazowa w `T`, przyszłe ceny w `(T, T+horizon]`; niejednoznaczna kolejność target/stop → `UNKNOWN`; niepełny horyzont → `CENSORED`, chyba że pozytyw jest już jednoznaczny i kontrakt na to pozwala. |

---

## 5. Wyniki testów — szczegółowe

### 5.1. Testy Etapu 4.2 i historyczne (HEAD)

```bash
python -m unittest ml.tests.test_etap4_2_semantics -v
```

**Wynik:** `Ran 34 tests ... OK`

```bash
python -m unittest discover -s ml/tests -p 'test_historical*.py'
```

**Wynik:** `Ran 91 tests ... OK`

### 5.2. Pełny zestaw ML — domyślna lokalna baza

```bash
python -m unittest discover -s ml/tests -p 'test_*.py'
```

**Wynik:** `Ran 463 tests ... FAILED (errors=1, skipped=6)`

| Test | Wynik | Szczegół |
|---|---|---|
| `ml.tests.test_bot_capture.AcceptedPaperCaptureTests.test_accepted_paper_entry_records_and_persists_its_decision_id` | ERROR | `KeyError: 'pool|momentum_fast'` w oczekiwaniu na wpis decyzji |
| Pozostałe 462 | OK / 6 skipped | — |

### 5.3. Testy runtime — domyślna lokalna baza

```bash
python -m unittest discover -s tests -p 'test_*.py'
```

**Wynik:** `Ran 62 tests ... FAILED (failures=3)`

| Test | Wynik | Szczegół |
|---|---|---|
| `tests.test_entry_slippage.EntrySlippageTests.test_slippage_bps_uses_expected_price` | FAIL | `expected 25.0 != 0.0` (`allowed entry set empty`) |
| `tests.test_entry_slippage.EntrySlippageTests.test_slippage_bps_without_expected_price` | FAIL | `expected 1 != 0` (`engine.done` pusty) |
| `tests.test_entry_slippage.EntrySlippageTests.test_expected_price_from_market_snapshot` | FAIL | `expected price != None` (`engine.pos` pusty) |
| Pozostałe 59 | OK | — |

### 5.4. Baseline sprzed Etapu 4.2 (`5a3e4b2`)

```bash
# w /tmp/opencode/etap42_before
python -m unittest discover -s ml/tests -p 'test_*.py'      # 429 tests OK, 6 skipped
python -m unittest discover -s tests -p 'test_*.py'         # 62 tests OK
```

Wszystkie cztery powyższe testy przechodzą indywidualnie na baseline.

### 5.5. HEAD z czystą bazą danych

```bash
CRYPTBOT_DB_PATH=/tmp/opencode/etap42_before/ml/data/ml_events.sqlite3 \
  python -m unittest ml.tests.test_bot_capture ml.tests.test_etap4_2_semantics
# OK

CRYPTBOT_DB_PATH=/tmp/opencode/etap42_before/ml/data/ml_events.sqlite3 \
  python -m unittest discover -s ml/tests -p 'test_*.py'
# Ran 463 tests ... OK (skipped=6)

CRYPTBOT_DB_PATH=/tmp/opencode/etap42_before/ml/data/ml_events.sqlite3 \
  python -m unittest discover -s tests -p 'test_*.py'
# Ran 62 tests ... OK
```

**Wniosek:** liczba testów wzrosła o 34 (nowe testy semantyczne), a błędy znikają po podmianie bazy — nie są regresją kodu Etapu 4.2.

---

## 6. Osobna analiza błędów

### 6.1. `test_bot_capture.py`

**Test:** `AcceptedPaperCaptureTests.test_accepted_paper_entry_records_and_persists_its_decision_id`

**Objaw na HEAD z domyślną bazą:**

```text
KeyError: 'pool|momentum_fast'
```

Test oczekuje, że po zaakceptowaniu PAPER decision zapisana zostanie decyzja z kluczem `pool|momentum_fast`. W aktualnej bazie nie ma aktywnego profilu, który zezwalałby na `momentum_fast`, więc decyzja nie jest generowana.

**Porównanie z wersją sprzed Etapu 4.2:**

| Wersja | Wynik testu |
|---|---|
| `5a3e4b2` (baseline) | PASS |
| `14ff6c1` / `8720646` z domyślną bazą | ERROR |
| `8720646` z czystą bazą (baseline DB) | PASS |

**Przyczyna:** stan bazy, nie kod historyczny. `git diff 5a3e4b2..HEAD -- dex_bot.py ml/ml_base/historical` nie wykazuje zmian wpływających na decyzje PAPER.

### 6.2. `test_entry_slippage.py`

**Testy:** trzy testy klasy `EntrySlippageTests` opisane w §5.3.

**Objaw na HEAD z domyślną bazą:** brak dozwolonych ram (`allowed entry set empty`), w konsekwencji puste `engine.done` i `engine.pos`.

**Porównanie z wersją sprzed Etapu 4.2:**

| Wersja | Wynik |
|---|---|
| `5a3e4b2` (baseline) | 3/3 PASS |
| `14ff6c1` / `8720646` z domyślną bazą | 3/3 FAIL |
| `8720646` z czystą bazą | 3/3 PASS |

### 6.3. Główna przyczyna obu grup błędów — aktywny profil adaptacyjny

Odczyta stan z `ml/data/ml_events.sqlite3`:

| Pole (kolumna DB) | Wartość |
|---|---|
| `profile_id` | `1891b419-eb09-4b5e-9a4c-aa9059cf2c74` |
| `status` | `COOLDOWN` |
| `mode` | `PAPER_ADVISORY` |
| `ranking_json` | `["NOT_RECORDED", "BEARISH"]` |
| `evidence_json` | `{"allocation": {"NOT_RECORDED": 0.5, "BEARISH": 0.5}, "rationale": "hysteresis -> keep previous ranking", "regime": "SIDEWAYS"}` |
| `activated_at` | `1795728454.7616396` |
| `created_at` | `1795728454.7869093` |

W baseline (`5a3e4b2`) tabela profili adaptacyjnych jest pusta. `get_active_adaptive_profile()` zwraca słownik z kluczami `ranking` i `evidence` (odczytanymi z kolumn `ranking_json` i `evidence_json`). `dex_bot.Engine._adaptive_allowed_arms()` robi przeciwko zestawowi `ARMS`:

```python
# dex_bot.py (bez zmian w Etapie 4.2)
def _adaptive_allowed_arms(self):
    if not PAPER_ADAPTIVE_MODE:
        return set(ARMS)
    profile = get_active_adaptive_profile()
    if profile is not None:
        status = str(profile.get("status", "")).upper()
        if status == "WAIT" and PAPER_ADAPTIVE_WAIT:
            return set()
        ranking = profile.get("ranking") or profile.get("recommended_ranking") or []
        if ranking:
            allowed = set(ranking) & set(ARMS)
            ...
            if allowed:
                return allowed
            if PAPER_ADAPTIVE_WAIT:
                return set()
    return set(ARMS)
```

Ponieważ `NOT_RECORDED` i `BEARISH` nie są nazwami ramion z `ARMS`, `allowed = set()`, a domyślne `PAPER_ADAPTIVE_WAIT=true` powoduje zwrócenie pustego zbioru zamiast wszystkich ramion. Skutek: silnik nie otwiera pozycji, więc testy oczekujące wpisów decyzji/pozycji kończą się błędem.

**Weryfikacja przyczyny:**

1. Wyczyszczenie `__pycache__` — bez zmiany.
2. Skopiowanie `.env` do baseline — bez zmiany.
3. Uruchomienie HEAD z `CRYPTBOT_DB_PATH` wskazującym na czystą bazę baseline — **wszystkie testy przechodzą**.

**Klasyfikacja:** błędy środowiskowe (zanieczyszczony stan bazy runtime), **niezwiązane z Etapem 4.2**. Zalecenie: przed testami używać świeżej bazy lub ustawić `CRYPTBOT_DB_PATH` na izolowaną kopię. Nie zmieniano lokalnej bazy audytora.

---

## 7. Provenance i wersjonowanie

- `CONTRACT_VERSION = 2` — nowy kontrakt pokrycia źródła.
- Każda `FeatureValue` i `LabelResult` zawiera `calculator_version`, `source`, `formula`/`method` oraz `provenance`.
- `SourceCoverageInterval` wiąże pokrycie z `source_id`, przedziałem czasu, statusem, `import_id`/`partition_id` i provenance.
- Wyniki etykiet zawierają `feature_snapshot_id`/`token_id`/`mint`, horyzont i status.
- Mitsy: wyłącznie `TOKEN_MINT` z potwierdzoną normalizacją i provenance.
- Surowe zdarzenia nie są modyfikowane; wyniki są zapisywane atomowo.

---

## 8. Przykład z małego fixture'a (wejście → wyjście)

> **Uwaga audytowa:** przykład w podstawowym raporcie Etapu 4.2 używał interwału pokrycia `T → T+24h` dla cech liczonych wstecz. Dosłowne odtworzenie daje `completeness_24h = UNKNOWN` i `missing_intervals_24h = 1440`. Poniżej podano poprawiony, jednoznaczny przykład z pokryciem historycznym `T-24h → T`, zgodny z definicją cech.

**Wejście:**

```json
{
  "mint": "FIXTURE_MINT",
  "snapshot_time": 1700003600,
  "events": [
    {"event_type": "TOKEN_MINT", "mint": "FIXTURE_MINT", "event_time": 1700000000,
     "observed_at": 1700000000, "status": "CONFIRMED",
     "provenance": {"source": "normalizer_v2", "normalizer_confirmed": true}},
    {"event_type": "SWAP", "mint": "FIXTURE_MINT", "event_time": 1700000005,
     "observed_at": 1700000010, "status": "CONFIRMED"}
  ],
  "source_coverage": [
    {"source_id": "gecko_import", "start_time": 1699917200, "end_time": 1700003600,
     "status": "CONFIRMED", "import_id": "imp-42", "partition_id": "p-1"}
  ]
}
```

**Wyjście (cechy):**

| Cecha | Wartość | Status |
|---|---|---|
| `token_age` | `3600.0` | `VALID` |
| `time_since_first_observed` | `3595.0` | `VALID` |
| `completeness_24h` | `100.0` | `VALID` |
| `missing_intervals_24h` | `0` | `VALID` |
| `active_pools_count` | `0` | `UNKNOWN` (brak `CONFIRMED` lifecycle edge) |

**Wyjście (etykieta):**

```json
{
  "label": "survived_24h",
  "value": null,
  "status": "SOURCE_BLOCKED",
  "reason": "no_survival_evidence",
  "calculator_version": "labels_4_2"
}
```

---

## 9. Znane ograniczenia i statusy SOURCE_BLOCKED

- **`survived_24h`** — bez jawnego `survival_evidence` zawsze `SOURCE_BLOCKED`; archiwum zdarzeń nie dowodzi ciągłej płynności.
- **`inactivity_24h`** — przy braku metadanych pokrycia `SOURCE_BLOCKED`, przy częściowym `CENSORED`.
- **`migration_observed_24h`** — bez `CONFIRMED` lifecycle edge `SOURCE_BLOCKED`; `POOL_CREATE` i `INFERRED` nie wystarczają.
- **`active_pools_count`** — `UNKNOWN` bez potwierdzonych relacji lifecycle.
- **`token_age`** — `UNKNOWN`, gdy brak potwierdzonego `TOKEN_MINT` lub czasy mintu są sprzeczne.
- **`completeness_*` / `missing_intervals_*`** — `UNKNOWN`, gdy brak `SourceCoverageInterval`; nie wyprowadzamy pokrycia z aktywności.
- Brak rzeczywistych metadanych pokrycia w surowych importach — powyższe pola pozostaną `SOURCE_BLOCKED` do czasu dostarczenia wiarygodnych manifestów źródła.

Audyt nie fabrykował metadanych, aby uzyskać status `VALID`.

---

## 10. Potwierdzenie bezpieczeństwa

- Nie zmieniono `dex_bot.py`, strategii, execution, `portfolio_allocator.py`, `risk_engine.py`.
- Nie zmieniono `RESEARCH_ONLY` ani `can_place_trade=False`.
- Nie włączono LIVE ani autoryzacji zleceń przez ML.
- Nie wykonano masowego importu, zapytań sieciowych, treningu, backtestu ani budowy finalnego datasetu.
- Nie zmieniono plików wejściowych ani surowych danych; nowy raport jest jedynym dodanym artefaktem tego audytu.

---

## 11. Wniosek końcowy

Etap 4.2 został zaimplementowany i zweryfikowany zgodnie z kryteriami akceptacji. Rozszerzony audyt potwierdza:

1. `token_age` nie jest zgadywany z pierwszego eventu.
2. Completeness nie jest liczona z aktywności, lecz z potwierdzonego pokrycia źródła.
3. Point-in-time uwzględnia `observed_at`.
4. Survival, inactivity i migration wymagają realnego dowodu.
5. Drawdown jest liczony chronologicznie.
6. Niepełne dane dają jawne statusy niepełne, nie wynik pozytywny/negatywny.
7. CLI respektuje zakresy dat, limity i resume.
8. Testy semantyczne przechodzą (34/34; łącznie 91 historycznych).
9. Jedyny błąd ML i trzy błędy runtime w domyślnym środowisku są **wcześniejszym stanem bazy adaptacyjnej**, nie regresją Etapu 4.2 — potwierdzono przez porównanie z `5a3e4b2` i uruchomienie na czystej bazie.

**Rekomendacja:** przed kolejnym etapem ustawić izolowany `CRYPTBOT_DB_PATH` dla testów. Nie rozpoczynać Etapu 5 bez osobnej akceptacji.
