# CryptoBot — raport naprawy Etapu 4.2

**Status: DONE** (zakres Etapu 4.2; istniejące, niezwiązane błędy w testach runtime opisano osobno)

Data: 2026-11-26  
Ostatni commit Etapu 4.1: `5a3e4b2`  
Branch: `main`

---

## 1. Zakres i zasady

Zrealizowano wyłącznie naprawy semantyczne w istniejącym pakiecie
`ml/ml_base/historical/`. Nie utworzono drugiego pipeline'u. Nie zmieniono
`dex_bot.py`, strategii, execution, portfolio allocator, risk engine ani ścieżek
PAPER/LIVE. Nie wykonano żadnych zapytań sieciowych ani masowego importu.
Wszystkie testy są offline i deterministyczne.

**Provenance:** każdy wynik cechy zawiera `feature_snapshot_id`, wersję zbioru
cech, wersję normalizatora, watermark zdarzeń i liczbę użytych zdarzeń.
Każda etykieta zawiera `label_id`, `feature_snapshot_id`, mint, snapshot time,
horyzont, status, wartość i pełną provenance.

**Wersjonowanie:** dodano `SourceCoverageInterval` i podniesiono
`CONTRACT_VERSION` z `1` do `2`. Migracja jest addytywna — stare kontrakty
pozostają ważne; nowe pola są opcjonalne.

---

## 2. Zmodyfikowane i dodane pliki

| Plik | Zmiana |
|---|---|
| `ml/ml_base/historical/contracts.py` | `SourceCoverageInterval`, `COVERAGE_STATUSES`, `CONTRACT_VERSION=2` |
| `ml/ml_base/historical/features.py` | confirmed-mint token age, PIT/observed_at, coverage-based completeness, proof-based active pools, batch coverage/edges |
| `ml/ml_base/historical/labels.py` | status `SOURCE_BLOCKED`, proof-based survival/inactivity/migration, chronological drawdown, ambiguity target/stop, walidacja required features |
| `ml/ml_base/historical/feature_registry.py` | nowe definicje `completeness_24h`/`missing_intervals_24h`, poprawione opisy i statusy implementacji |
| `ml/ml_base/historical/label_registry.py` | `implementation_status`, doprecyzowanie definicji survival/migration/drawdown |
| `ml/ml_base/historical/cli.py` | zakresy dat, limity, resume, osobne checkpoints, atomic writes, dry-run bez artefaktów |
| `ml/tests/test_historical_features.py` | aktualizacja oczekiwań pod nową semantykę |
| `ml/tests/test_historical_labels.py` | aktualizacja oczekiwań: `SOURCE_BLOCKED`/`CENSORED` zamiast pozytywu |
| `ml/tests/test_etap4_2_semantics.py` | **nowy:** 34 testy semantyczne i CLI |

Nie ruszano pozostałych plików w drzewie roboczym (usunięte/przeniesione
dokumenty oraz nieśledzone kopie speców są pozostałością wcześniejszych etapów).

---

## 3. Znalezione problemy i naprawy

### 3.1 `token_age`

**Problem:** ETAP 4.1 wyliczał wiek tokena od pierwszego dostępnego zdarzenia,
co jest równoznaczne z zgadywaniem czasu utworzenia.

**Naprawa:** `token_age` korzysta wyłącznie z wpisów `TOKEN_MINT`, które mają
poprawny `event_time`, mint oraz status normalizacji niebędący `REJECTED` ani
`UNSUPPORTED_FORMAT`. Konflikt kilku różnych czasów mintu daje `UNKNOWN`.
Brak mintu daje `UNKNOWN` (lub `INSUFFICIENT_DATA`, gdy nie ma żadnych
użytecznych zdarzeń). Mint po snapshotcie jest odrzucany przez filtr PIT.
Czas pierwszej obserwacji pozostaje w `time_since_first_observed`.

**Definicja:** `token_age = snapshot_time - confirmed_TOKEN_MINT.event_time`
w sekundach; wartość tylko przy jednym, jednoznacznym, potwierdzonym czasie.

### 3.2 `time_since_first_observed`

**Definicja:** czas od najwcześniejszego `observed_at` wśród zdarzeń
dostępnych w chwili snapshotu; gdy `observed_at` brakuje, od najwcześniejszego
`event_time`. To osobna cecha i nigdy nie jest używana jako substytut `token_age`.

### 3.3 `completeness_*` i `missing_intervals_*`

**Problem:** ETAP 4.1 utożsamiał minuty z transakcjami z minutami objętymi
danymi.

**Naprawa:** wprowadzono minimalny, wersjonowany kontrakt
`SourceCoverageInterval` (`source_id`, `start_time`, `end_time`, `status`,
`import_id`, `partition_id`, `record_count`, `provenance`). Kompletność jest
liczona wyłącznie z potwierdzonych interwałów pokrycia. Liczba eventów w jednej
minucie nie ma wpływu na wynik.

**Definicja:**

* `completeness_1h`/`completeness_24h` = (liczba minut z potwierdzonym
  pokryciem źródła / długość okna) × 100, w procentach.
* `missing_intervals_1h`/`missing_intervals_24h` = długość okna minus liczba
  minut z potwierdzonym pokryciem.
* Brak metadanych, konflikt dwóch źródeł bez `aggregation_rule`, albo same
  niepotwierdzone interwały → `UNKNOWN`.
* Jawny status `GAP` pozostaje luką pokrycia i jest wliczany do brakujących minut.
* `aggregation_rule="intersection"` pozwala jawnie połączyć wiele źródeł.

**Uwaga:** w obecnych fixture'ach nie ma prawdziwych metadanych pokrycia.
Dlatego bez podania `SourceCoverageInterval` cechy completeness mają status
`UNKNOWN`, a etykiety zależne od pokrycia — `SOURCE_BLOCKED`/`CENSORED`.
To jest zamierzona, jawna blokada źródłowa, nie brak implementacji.

### 3.4 Point-in-time i `observed_at`

Dla cech snapshotu w chwili `T` użyte są wyłącznie zdarzenia, dla których
`event_time <= T` oraz (jeśli podano) `observed_at <= T`. Dla etykiet zdarzenia
przyszłe muszą mieć `T < event_time <= T+horizon` oraz
`observed_at <= T+horizon`. `ingested_at` nigdy nie jest używany jako dowód
dostępności. Test `test_observed_at_after_snapshot_does_not_leak` oraz
`test_future_events_only_used_by_labels` potwierdzają rozdzielenie.

### 3.5 `survived_24h`

**Problem:** ETAP 4.1 dawał `POSITIVE`, gdy horyzont był w pełni zaobserwowany.

**Naprawa:** pełny horyzont nie jest dowodem. Pozytyw wymaga jawnego
`survival_evidence`. Bez dowodu: `SOURCE_BLOCKED`. Przedwczesny koniec
obserwacji: `CENSORED`.

### 3.6 `inactivity_24h`

Brak eventów jest uznawany za brak aktywności wyłącznie przy pełnym,
potwierdzonym pokryciu źródła przez całe 24h. Nieznane pokrycie →
`SOURCE_BLOCKED`, częściowe → `CENSORED`. Nie ma odwołania do nieistniejącej
cechy `completeness_24h` — została zdefiniowana i zaimplementowana.

### 3.7 `migration_observed_24h`

Pozytyw wymaga relacji lifecycle o statusie `CONFIRMED`, z `from_id` równym
mintowi, powiązaniem migracyjnym/token→pool i opcjonalnym timestampem w
horyzoncie. `INFERRED` nie jest promowane. Samo `POOL_CREATE` nie wystarcza.
Przy braku dowodu i niepełnym pokryciu wynik to `SOURCE_BLOCKED`, nigdy
`VALID_NEGATIVE`.

### 3.8 `drawdown_*`

**Definicja:** maksymalny spadek od wcześniejszego running peak do późniejszej
ceny, liczony chronologicznie. Seria zaczyna się od ceny bazowej w `T`.
Wynik jest **dodatnim procentem** straty (np. `50.0` oznacza -50%).
Poprzednia formuła `(max-min)/max` została usunięta — test
`test_drawdown_uses_chronology_min_before_peak` pokazuje, że minimum przed
szczytem nie jest liczone jako strata.

### 3.9 `max_return` i etykiety progowe

Cena bazowa: ostatni wiarygodny punkt `event_time <= T` i `observed_at <= T`.
Przyszłe ceny: `(T, T+horizon]`. `hit_+50pct_*` wymaga faktycznej ceny
`>= 1.5 × base`. Jeśli target i stop zostaną osiągnięte w tej samej
nierozróżnialnej chwili, wynik to `UNKNOWN` (`_ambiguous_target_stop`).
Niepełny horyzont daje `CENSORED`, chyba że próg został jednoznacznie osiągnięty
wcześniej — wtedy `hit` może rozstrzygnąć się pozytywnie.

### 3.10 `active_pools_count`

**Problem:** ETAP 4.1 zliczał wszystkie zaobserwowane `POOL_CREATE`.

**Naprawa:** liczone są wyłącznie pule potwierdzone jako aktywne przez
wiarygodne lifecycle edges (`CONFIRMED`, typ zawierający `create`/`active`/
`add`/`pool`, bez `close`/`remove`/`migrate`/`end`). Brak dowodu → `UNKNOWN`.
Koniec archiwum nie jest traktowany jako zamknięcie puli.

### 3.11 CLI

* `features --build` i `labels --build` filtrują snapshoty do `--from`–`--to`.
* snapshoty bez `snapshot_time` dostają `snapshot_time = --to`.
* respektują `--max-mints`, `--max-records`, `--max-bytes`.
* `--resume` waliduje `input_checksum`, `date_from`, `date_to` oraz checksum
  istniejącego outputu; niezgodność kończy się czytelnym błędem.
* Osobne checkpoints: `feature_checkpoint.json` i `label_checkpoint.json`.
* `--dry-run` nie tworzy katalogów, plików wyjściowych ani manifestów.
* Zapis jest atomowy (`*.tmp` + `os.replace`); checkpoint `completed` jest
  zapisywany dopiero po weryfikacji zapisu.
* Raport CLI zawiera `input_records`, `records_in_range`, `generated`,
  `skipped`, `errors` i ścieżkę outputu.
* `--from > --to`, zły format daty i niepoprawne limity kończą się kodem `1`.

---

## 4. Testy i komendy

### 4.1 Testy ETAPU 4.2 i historyczne

```bash
python -m unittest ml.tests.test_etap4_2_semantics -v
# Ran 34 tests ... OK

python -m unittest discover -s ml/tests -p 'test_historical*.py'
# Ran 91 tests ... OK
```

Testy obejmowały m.in.: token age vs first observed, konflikt mintów, mint po
snapshocie, `observed_at > snapshot`, completeness bez metadanych, pełne
pokrycie bez eventów, częściowe pokrycie, jawną lukę, dwa źródła, survival bez
dowodu, inactivity przy nieznanym pokryciu, `POOL_CREATE` bez relacji,
`INFERRED` vs `CONFIRMED`, drawdown w obie strony chronologii, target/stop w
jednej chwili, brak wymaganych danych, cenzurę, zakres dat, `max_records`,
resume, suchy przebieg, determinizm i provenance.

### 4.2 Pełny zestaw ML

```bash
python -m unittest discover -s ml/tests -p 'test_*.py'
# Ran 463 tests ... FAILED (errors=1, skipped=6)
```

Jedyny błąd: `ml/tests/test_bot_capture.py::test_accepted_paper_entry_records_and_persists_its_decision_id`
(`KeyError: 'pool|momentum_fast'`). Test dotyczy proxy trading runtime i nie
został zmieniony w tym etapie; w drzewie roboczym nie ma zmian w `dex_bot.py`,
execution, risk ani portfolio.

### 4.3 Testy runtime (katalog główny)

```bash
python -m unittest discover -s tests -p 'test_*.py'
# Ran 62 tests ... FAILED (failures=3)
```

Trzy niezwiązane błędy w `tests/test_entry_slippage.py` i konfiguracji ARMs
(brak oczekiwanych pozycji). Nie są one wywołane przez kod historyczny ETAPU 4.2.

### 4.4 Statyczna weryfikacja zakresu zmian

```bash
git diff --stat -- dex_bot.py execution portfolio risk_engine
# (brak zmian)
git status --short
# zmiany wyłącznie w ml/ml_base/historical/, ml/tests/ i docs/reports/
```

---

## 5. Przykład z małego fixture'a

Wejście:

```json
{
  "mint": "MMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMM",
  "snapshot_time": "2021-01-01T00:00:00Z",
  "events": [
    {
      "event_type": "TOKEN_MINT",
      "event_time": "2020-12-31T23:00:00Z",
      "observed_at": "2020-12-31T23:00:05Z",
      "source_id": "solarchive"
    }
  ],
  "source_coverage": [
    {
      "source_id": "solarchive",
      "start_time": "2021-01-01T00:00:00Z",
      "end_time": "2021-01-02T00:00:00Z",
      "status": "CONFIRMED",
      "import_id": "imp-1",
      "partition_id": "part-1",
      "provenance": {"kind": "fixture"}
    }
  ]
}
```

Wynik (skrócony):

```json
{
  "features": {
    "token_age": {"value": 3600, "quality": "VALID"},
    "time_since_first_observed": {"value": 3595, "quality": "VALID"},
    "completeness_24h": {"value": 100.0, "quality": "VALID"}
  },
  "quality_status": "VALID"
}
```

Dla etykiety `survived_24h` na tym samym fixture'ach, bez `survival_evidence`:
`status = SOURCE_BLOCKED`, `value = null`. To pokazuje, że pełne pokrycie nie
zostało uznane za dowód przetrwania.

---

## 6. Znane ograniczenia i pozostałe blokady

* Nie ma prawdziwych metadanych `SourceCoverageInterval` w żadnym imporcie.
  Dopóki importer nie zacznie emitować takich interwałów, completeness pozostaje
  `UNKNOWN`, a inactivity/migration — `SOURCE_BLOCKED`. Celowo nie
  sfabrykowano metadanych, aby uzyskać status `VALID`.
* Nie ma wiarygodnych zdarzeń zamknięcia płynności ani potwierdzonego
  `survival_evidence`. `survived_24h` pozostaje `SOURCE_BLOCKED` bez dowodu.
* Relacje lifecycle z Etapu 2 nie są automatycznie wczytywane przez CLI do
  etykiet; można je przekazać przez `lifecycle_edges`. Migracja bez takiej
  relacji pozostaje `SOURCE_BLOCKED`.
* Nie rozpoczęto treningu ML, budowy finalnego datasetu, backtestu ani
  masowego importu. `RESEARCH_ONLY` i `can_place_trade=False` pozostały
  niezmienione. LIVE nie został włączony.

---

## 7. Potwierdzenie bezpieczeństwa

* Nie zmieniono `dex_bot.py`, strategii, execution, portfolio allocator,
  risk engine ani ścieżek PAPER/LIVE.
* Nie dodano żadnej możliwości autoryzowania transakcji przez ML.
* Nie wykonano zapytań sieciowych ani zapisu do surowych danych wejściowych.
* Wszystkie wynikiETAPU 4.2 mają jawny status jakości; brak dowodu nigdy nie
  został zmapowany na `POSITIVE`/`NEGATIVE`.
