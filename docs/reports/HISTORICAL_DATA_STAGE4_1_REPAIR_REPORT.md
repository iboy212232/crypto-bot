# CryptoBot — ETAP 4.1: Krytyczna naprawa Feature Engineering + Label Generation

STATUS: DONE (for repaired scope; source-blocked features remain unavailable)

## 1. Placeholdery i naprawy

- `features._compute_token_age`: zwracało `0`; teraz liczy różnicę `snapshot_time - confirmed_creation_time` (preferuje zdarzenia `TOKEN_MINT`, inaczej najwcześniejszy wiarygodny event <= snapshot).
- `features._compute_event_counts`: nie uwzględniało `snapshot_time` i okna; teraz filtruje `[T-window, T]`, parse okien z jednostkami (`1m`, `5m`, `1h`, ...).
- `compute_feature_snapshot`: filtruje zdarzenia point-in-time (event_time <= T i observed_at <= T).
- Parsowanie okna `event_count_*`: wyciągało tylko cyfry; teraz `window_to_minutes` obsługuje jednostki.
- `_compute_completeness`: liczyło eventy/minuty i mogło przekroczyć 100%; teraz pokrycie minut w oknie, cap 100%.
- Cechy cenowe: nie zwracają już `VALID` przy `value=None`; zwracają `INSUFFICIENT_DATA`/`UNKNOWN`.
- `buy_count_1m`, `sell_count_1m`: liczą tylko `SWAP` z wiarygodnym `side`.
- `unique_wallets_1h`, `hhi_1h`: pozostają jawnie niedostępne (`SOURCE_BLOCKED`), bez zgadywania.
- `source_event_watermark`: używa `max(event_time)` zamiast `min`.
- Batch default `snapshot_time`: sortuje czasy i bierze ostatni.
- `feature_snapshot_id`: uwzględnia wartości, statusy jakości, watermark i wersje.
- Walidacja `feature_names`: nieznane nazwy powodują `ValueError`.
- `labels.has_required_data`: faktycznie sprawdza dostępność ceny bazowej i konfliktów pool/quote.
- Etykiety binarne: wymagają rzeczywistego przekroczenia progu +50% w przyszłym horyzoncie.
- Etykiety ciągłe: zwracają obliczony `max_return`/drawdown, nie `positive_value`.
- Osobne kalkulatory: `max_return_*`, `hit_+50pct_*`, `drawdown_*`, `survived_24h`, `inactivity_24h`, `migration_observed_24h`.
- `_check_censorship`: `None` oznacza cenzurę (nie pełną obserwację).
- Labeler rozdziela dane bazowe `<=T` i przyszłe `(T, T+horizon]`.
- `migration_observed_24h`: wymaga edge w przyszłym horyzoncie.
- Kolejność target/stop: oparta na uporządkowanych obserwacjach cenowych.
- `feature_snapshot_id` i provenance przyszłych obserwacji w output labela.
- `cli.py`: `features`/`labels --build` wykonują kalkulatory i zapisują wyniki, manifest i checkpoint.
- `--dry-run` działa i nie zapisuje artefaktów.
- Limity `max_mints`, `max_records`, `max-bytes`, zakres czasu egzekwowane.
- Osobne checkpointy: `feature_checkpoint.json`, `label_checkpoint.json`.
- `features`/`labels --status` czytają odrębne checkpointy.
- Parser przyjmuje `--input`, `--output`, `--feature-snapshots`, `--data-dir`.
- Naprawiono `assertHasAttr` w testach (hasattr + assertTrue).
- Naprawiono zakres/import `json` w `verify`.

## 2. Registry statusy

Feature registry: `IMPLEMENTED`, `SOURCE_BLOCKED`, `NOT_IMPLEMENTED` przez `implementation_status`.

IMPLEMENTED: token_age, time_since_first_observed, event_count_*, buy_count_1m, sell_count_1m, price_change_*, max_price_*, completeness_1h, missing_intervals_1h, active_pools_count.

SOURCE_BLOCKED: unique_wallets_1h, hhi_1h, liquidity_last_observed, liquidity_change_1h.

NOT_IMPLEMENTED: brak pozostałych; wszystkie zarejestrowane cechy mają jawny status.

Label registry: wszystkie zarejestrowane etykiety mają `implementation_status=IMPLEMENTED`.

## 3. Reguły czasu i leakage

- Timestampy parsowane do UTC przez `parse_utc`.
- Okna przez `window_to_minutes` z jednostkami.
- Cechy używają wyłącznie zdarzeń z `event_time` w `[T-window, T]`.
- Zdarzenia z `event_time > T` nie wpływają.
- `observed_at > T` wyklucza zdarzenie.
- Zdarzenia z nieznanym czasem są pomijane.
- Labeler rozdziela dane bazowe `<=T` i przyszłe `(T, T+horizon]`.
- Pełny horyzont wymaga potwierdzonego `observation_end_time` >= `T+horizon`; inaczej `CENSORED`.
- Brak `observation_end_time` nie oznacza pełnej obserwacji.

## 4. CLI

Przykłady:

```
features --build --input events.json --output features.jsonl --from ... --to ...
labels --build --input events.json --feature-snapshots features.jsonl --output labels.jsonl --from ... --to ...
```

- `--plan` nie zapisuje danych.
- `--build` wykonuje kalkulatory i zapisuje atomowo.
- `--dry-run` nie zapisuje artefaktów.
- Limity egzekwowane, checkpoint/manifest z checksumami.

## 5. Testy

Komendy:

```
python -m unittest ml.tests.test_historical_features ml.tests.test_historical_labels ml.tests.test_historical_verify
python -m unittest discover -s ml/tests -p 'test_historical*.py'
python -m unittest discover -s ml/tests -p 'test_*.py'
```

Wyniki:
- `test_historical_features` + `test_historical_labels` + `test_historical_verify`: 31 tests, OK.
- `discover test_historical*.py`: 91 tests, OK.
- `discover test_*.py`: 429 tests, 1 pre-existing error in `test_bot_capture` (unrelated to this stage), 6 skipped.

## 6. Bezpieczeństwo

- Nie zmieniono `dex_bot.py`, strategii, allocators, execution, risk engine, GUI.
- Nie zmieniono PAPER/SHADOW/LIVE.
- Brak sieci, brak treningu/backtestu, RESEARCH_ONLY.

## 7. Ograniczenia

- Cechy wallet/liquidity pozostają source-blocked do czasu dostępności wiarygodnych danych źródłowych.
- `token_age` używa potwierdzonego czasu utworzenia jeśli dostępny, inaczej najwcześniejszego zdarzenia (fallback).
