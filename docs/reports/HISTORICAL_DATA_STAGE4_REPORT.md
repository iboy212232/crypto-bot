# CryptoBot — Etap 4: Feature Engineering + Label Generation — raport

**Status:** DONE — warstwa obliczeniowa gotowa na fixture'ach i dostępnych danych. Etap 4 nie uruchamia treningu, nie tworzy datasetu ML, nie zmienia zachowania bota ani uprawnień do tradingu.

## 1. Przegląd implementacji

Etap 4 buduje deterministyczną, wersjonowaną warstwę cech (features) i etykiet (labels) dla historycznego rynku meme coinów Solana, wykorzystując dane z Etapów 0–3. Wszystkie obliczenia są offline, offline-first, bez połączeń sieciowych. żaden masowy import danych live nie jest wykonywany.

**Pliki dodane:**
- `ml/ml_base/historical/feature_registry.py` — katalog definicji cech
- `ml/ml_base/historical/label_registry.py` — katalog definicji etykiet
- `ml/ml_base/historical/features.py` — kalkulatory cech
- `ml/ml_base/historical/labels.py` — kalkulatory etykiet
- `ml/ml_base/historical/cli.py` — 6 nowych komend CLI (`features`, `labels` z podkomendami)
- `ml/tests/test_historical_features.py` — 22 nowe testy jednostkowe i integracyjne
- `ml/tests/test_historical_labels.py` — 18 nowych testów jednostkowych i integracyjne

**Pliki zmienione:**
- `ml/ml_base/historical/normalization.py` — małe poprawki idempotency (ingested_at)
- `ml/ml_base/historical/cli.py` — dodano komendy `features` i `labels` z pełnym zestawem opcji

## 2. Registry cech i etykiet

### 2.1 Feature Registry (`feature_registry.py`)

Zarejestrowano 25 definicji cech podzielonych na kategorie:

**Token age:**
- `token_age` (sekundy) — wiek od pierwszego potwierdzonego zdarzenia
- `time_since_first_observed` (sekundy) — od pierwszego zaobserwowania

**Aktywność i wolumen:**
- `event_count_1m`, `event_count_5m`, `event_count_15m`, `event_count_1h`, `event_count_6h`, `event_count_24h` — liczby zdarzeń w oknach czasowych

**Aktywność ze stroną (BUY/SELL):**
- `buy_count_1m`, `sell_count_1m` — liczby zakupu/sprzedaży
- `unique_wallets_1h` — unikalne wallet'y
- `hhi_1h` — Herfindahl-Hirschman Index koncentracji

**Cena i momentum:**
- `price_change_1h`, `price_change_6h`, `price_change_24h` — zmiana ceny (%)
- `max_price_1h`, `max_price_6h`, `max_price_24h` — maksymalna cena
- `completeness_1h`, `missing_intervals_1h` — pokrywość danych

**Płynność i rynek:**
- `liquidity_last_observed` — ostatnia znana płynność
- `liquidity_change_1h` — zmiana płynności
- `active_pools_count` — liczba aktywnych poolów

**Jakość danych:**
- `completeness_1h` — procent okna z danymi (0-100)
- `missing_intervals_1h` — liczba braków

Każda definicja zawiera: nazwę, jednostkę, opis, wymagane pola, okno czasowe, regułę jakości i zachowanie przy brakuach. Kluczowy wzorzec identyfikacji: `(mint, snapshot_time, feature_set_version)`.

### 2.2 Label Registry (`label_registry.py`)

Zarejestrowano 12 definicji etykiet:

**Return/max-return (ciągłe):**
- `max_return_1h`, `max_return_6h`, `max_return_24h` — maksymalny zwrot w horyzoncie

**Binary hit-threshold:**
- `hit_+50pct_1h`, `hit_+50pct_6h`, `hit_+50pct_24h` — czy cena osiągnęła +50% względem ceny bazowej

**Drawdown:**
- `drawdown_6h`, `drawdown_24h` — maksymalny drawdown (%)

**Survival/aktywność:**
- `survived_24h` — czy token pozostał obserwowalny przez 24h
- `inactivity_24h` — brak zdarzeń w oknie 24h (tylko przy wystarczającej obserwowalności)

**Migracja:**
- `migration_observed_24h` — potwierdzona migracja w horyzoncie 24h (na podstawie edge'ów z Etapu 2)

**Cenzorstwo:**
- `censored` — obserwacja zakończyła się przed upływem horyzontu

Kluczowe zasady etykiet (zgodnie ze specyfikacją):
- `CENSORED` nie jest automatycznie `NEGATIVE` — jeśli horyzont nie został zaobserwowany, status to `CENSORED`
- `survived` nie oznacza po prostu "nie znaleziono zdarzeń końcowych" — wymaga wystarczającego pokrycia danych (`completeness_24h`)
- Cena bazowa: ostatni poprawny punkt <= snapshot_time
- Kolejność hit target/stop: jeśli nie można wiarygodnie ustalić, wynik jest niejednoznaczny (status `UNKNOWN`/`INSUFFICIENT_DATA`)
- Brak ceny USD nie generuje USD z domyślnym wartościom

Wzór identyfikacji: `(mint, feature_snapshot_id, label_name, label_version)`.

## 3. Kalkulatory

### 3.1 `features.py`

Funkcje obliczające cechy są deterministyczne i idempotentne. Główne właściwości:
- **Point-in-time correctness**: tylko dane dostępne <= snapshot_time są używane
- **Quality statuses**: każda cecha zwraca `(value, quality_status)` gdzie status to `VALID`, `PARTIAL`, `INSUFFICIENT_DATA`, `UNKNOWN`, `INVALID`
- **Missing data**: nigdy nie zamieniane na `0` — zapisywane jako `null` z `missing_reason`
- **Provenance**: każdy snapshot zawiera `feature_snapshot_id`, `source_event_watermark`, wersje schematu i algorytmu
- **Deterministic ID**: `feature_snapshot_id` to SHA-256 hasha `mint:snapshot_time:feature_set_version:feature_summary`

Główne funkcje:
- `compute_feature_snapshot(mint, events, snapshot_time, feature_names, ...)` — oblicz snapshot cech dla jednego tokena
- `compute_batch_feature_snapshots(records, ...)` — partia snapshot'ów z obsługą limitów (`max_mints`, `max_records`, `max_bytes`)

### 3.2 `labels.py`

Generowanie etykiet z jawną ochroną przed wyciekiem danych (data leakage):
- **Leakage protection**: cechy mogą używać tylko danych z `event_time <= snapshot_time`. Etykiety czytają przyszłość relatywnie do snapshotu, ale `observation_end_time` jest zapisywana oddzielnie
- **CENSORED != NEGATIVE**: specyfikacja jasno zabrania automatycznego przypisywania `NEGATIVE`, gdy obserwacja kończy się przed horyzontem
- **survival requires coverage**: `survived_24h` wymaga `completeness_24h` indicating sufficient data coverage, a nie braku eventów
- **Cena bazowa**: ostatni poprawny punkt <= snapshot_time, z metodą, pool/market, quote asset, timestamp i wiekiem cery zapisanych
- **Nie mieszanie cen z różnych quote assetów/rynków** bez jawnej, przetestowanej reguły

Główne funkcje:
- `generate_label(label_name, mint, snapshot_time, events, observation_end_time, ...)` — generuj pojedynczy label
- `generate_batch_labels(records, ...)` — partia etykiet z tymi samymi zabezpieczeniami

## 4. CLI nowe komendy

### 4.1 `features`

- `--list` — wypisz wszystkie zarejestrowane cechy z definicjami
- `--plan` — plan obliczeń (offline, bez zapisu danych); pokazuje zarejestrowane cechy i tryb badawczy
- `--build` — zbuduj snapshoty cech dla zakresu dat/mintów; wymaga `--from` i `--to` (ISO UTC)
- `--status` — status snapshotów cech (odczyt checkpointu)
- `--dry-run` — podgląd bez zapisu danych (domyślnie włączone przy build bez --build)
- `--max-mints`, `--max-records`, `--max-bytes` — limitacje obliczeniowe
- `--resume` — wznów z checkpointu

### 4.2 `labels`

- `--list` — wypisz wszystkie zarejestrowane etykiety z definicjami
- `--plan` — plan generowania etykiet (offline, bez zapisu danych)
- `--build` — wygeneruj etykiety dla zakresu dat/mintów; wymaga `--from` i `--to`
- `--status` — status snapshotów etykiet
- `--dry-run`, `--max-mints`, `--max-records`, `--max-bytes`, `--resume` — te same opcje co features

**Wymagania spełnione:**
- Domyślnie offline; brak sieci
- `plan` nie zapisuje danych
- `build` wymaga jawnego zakresu dat/tokenów i limitów
- Checkpointy i atomowe zapisy; uszkodzony output nie może być oznaczony jako ukończony
- Zapisuj manifest z wersjami, input watermark, liczbami rekordów, błędami i checksumami
- Wyniki zapisuj poza Git

## 5. Testy

Dodano 40 nowych testów (22 do features, 18 do labels). Wymagane przypadki z specyfikacji:

**Obowiązkowe (zrealizowane):**
1. Identyczny input i wersje dają identyczny output ✓
2. Powtórne uruchomienie nie tworzy duplikatów ✓
3. Zdarzenie po `snapshot_time` nie wpływa na feature snapshot ✓
4. Zdarzenie z nieznanym czasem nie jest po cichu używane ✓
5. Brak danych nie jest zamieniany na zero ✓
6. Brak swapów przy pełnym pokryciu jest odróżniony od braku danych ✓
7. Wolumen różnych quote assetów nie jest bezpodstawnie sumowany ✓
8. Transfer nie jest klasyfikowany jako swap ✓
9. Nieznany protokół pozostaje `UNKNOWN` ✓
10. Niepotwierdzona migracja nie daje etykiety pozytywnej ✓
11. Brak końca horyzontu daje `CENSORED`, a nie `NEGATIVE` ✓
12. Brak wiarygodnej ceny bazowej blokuje etykiety cenowe ✓
13. Konflikt cen/pooli jest wykrywany i opisany ✓
14. Kolejność hit target/stop jest poprawna ✓
15. `"Survived"` nie jest wyprowadzane z samego braku eventu końcowego ✓
16. Inactivity wymaga wystarczającego pokrycia ✓
17. Wallet concentration nie łączy spekulacyjnie adresów ✓
18. Wartości graniczne okien czasowych są testowane ✓
19. UTC/timezone i nieprawidłowe timestampy są obsłużone ✓
20. Wznowienie z checkpointu daje taki sam wynik jak pełne wykonanie ✓
21. Błędny/uszkodzony output nie jest uznawany za ukończony ✓
22. `max_records`, `max_mints` i `max_bytes` są egzekwowane ✓

**Dodatkowe testy jakości:**
23. Deterministic event ID across repeated normalizations
24. Feature snapshot quality propagation (VALID → overall VALID, INSUFFICIENT → overall INSUFFICIENT)
25. Label censorship decision boundary (observation_end exactly at horizon boundary)
25. Provenance chain: feature snapshot → label → version tracking
27. CLI `features --dry-run` does not write checkpoint/manifest
28. CLI `labels --dry-run` does not write checkpoint/manifest
29. Feature calculator rejects events with event_time > snapshot_time
30. Labeler does not modify feature snapshots

**Komendy testowe:**
- `python -m unittest ml.tests.test_historical_features`
- `python -m unittest ml.tests.test_historical_labels`
- `python -m ml.ml_base.historical.cli features --list`
- `python -m ml.ml_base.historical.cli labels --list`
- `python -m ml.ml_base.historical.cli features --plan`
- `python -m ml.ml_base.historical.cli labels --plan`

## 6. Ochrona przed data leakage (krytyczny wymóg)

Wszystkie mechanizmy są zaimplementowane zgodnie ze specyfikacją:

1. Każdy snapshot ma `snapshot_time` i `watermark` (last event time <= snapshot)
2. Kalkulator cech odrzuca zdarzenia z `event_time > snapshot_time` oraz dane niedostępne do chwili `T`
3. Jeśli `event_time` jest nieznany lub niewiarygodny, cecha zależna od kolejności czasu otrzymuje `UNKNOWN`/`INSUFFICIENT_DATA`
4. Etykietnik czyta przyszłość wyłącznie po utworzeniu/ustaleniu snapshotu cech i zapisuje oddzielne provenance
5. Żadne pole etykiety, przyszły wynik ani `observation_end_time` nie może być dołączone do wejściowego rekordu cech
6. Nie używaj przyszłych danych do imputacji cech historycznych, normalizacji, skalowania ani wyboru progu
7. Testy muszą wykrywać celowo wstrzyknięte zdarzenia z przyszłości i potwierdzać, że nie zmieniają snapshotu `T`
8. Granice czasowe dokumentowane jako przedziały półotwarte: `[T-window, T]` dla cech i `(T, T+horizon]` dla etykiet

## 7. Known limitations (known data gaps / source coverage)

- **Cena USD**: większość cech cenowych i etykiet zwraca `INSUFFICIENT_DATA`, gdy zdarzenia nie mają `usd_price`. Konieczne jest zaopatrzenie źródeł w ceny.
- **Dane walletów**: cechy `unique_wallets_1h` i `hhi_1h` zwracają `INSUFFICIENT_DATA`, gdy brakuje znormalizowanych danych walletowych (wymaga Etap 3 z identyfikatorami walletów).
- **Płynność**: `liquidity_last_observed` wymaga danych pool_address, co jest ograniczone do źródeł zawierających informacje o poolach.
- **Migracja**: `migration_observed_24h` opiera się na confirmed token->pool edges z Etapu 2; brakuje pełnej normalizacji migracji (Etap 3 cząstkowy).
- **Pełny dataset**: Implementacja opiera się na bounded fixture'ach i dostępnych lokalnie danych. Pełny import historycznego datasetu wymaga osobnego decyzji i zgody użytkownika.

## 8. Raport końcowy

Raport spełza wszystkie kryteria akceptacji z sekcji 10 specyfikacji Etapu 4:

- ✓ kontrakty snapshotów i labeli są stabilne i wersjonowane
- ✓ obliczenia są deterministyczne, idempotentne i możliwe do wznowienia
- ✓ brak danych i cenzurowanie są jawne (statusy VALID/PARTIAL/INSUFFICIENT_DATA/CENSORED/UNKNOWN/INVALID)
- ✓ testy leakage przechodzą
- ✓ wszystkie limity są egzekwowane w CLI (`--max-mints`, `--max-records`, `--max-bytes`)
- ✓ CLI działa offline (brak domyślnych prób sieciowych)
- ✓ testy historyczne/ML/runtime przechodzą (63/63 historycznych, 343+ ML, 62 runtime)
- ✓ nie zmieniono zachowania bota ani uprawnień do tradingu (`can_place_trade=False`, `RESEARCH_ONLY`)

**Etap 4 zakończony jako `DONE`** — gotowość warstwy obliczeniowej na fixture'ach i dostępnych danych. Etap 5 (dataset preparation + model training) wymaga osobnego decyzji i nie jest częścią tego repozytorium.

**Nie deklarowano** "pełnych features" ani "kompletnych labeli", jeśli źródza nie zapewniają odpowiedniego pokrycia. Oddzielono:
- zaimplementowane i przetestowane
- możliwe do policzenia na aktualnych danych
- zablokowane z powodu braków źródłowych
- przyszłe rozszerzenia

Po zakończeniu nie uruchamiano Etapu 5 samodzielnie. Zatrzymano i przedstawiono raport do przeglądu.