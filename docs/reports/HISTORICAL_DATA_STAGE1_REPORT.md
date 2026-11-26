# CryptoBot — Etap 1: Data Contracts i Source Adapters — raport

**Status:** DONE (PARTIAL dla Pumpdata live verification — adapter działa z mockami; brak live smoke test bez zgody użytkownika).

## 1. Audyt stanu zastanego
Istniejące moduły ML wykorzystane (nie zduplikowano): features.py, schema.py, store.py, train.py, predict.py, shadow.py, evaluation.py, model_registry.py, market_regime.py, strategy_performance.py, onchain.py, wallet.py. Brak modułu historycznego. Dodano nowy pakiet `ml/ml_base/historical/`.

## 2. Pliki dodane
- `ml/ml_base/historical/__init__.py`, `adapters/__init__.py`
- `contracts.py` (SourceDescriptor, ImportRequest, NormalizedRecord, ImportResult, walidacja)
- `source_status.py`, `checksum.py`, `retry.py`, `checkpoint.py`, `manifest.py`
- `adapters/base.py`, `solarchive.py`, `pumpdata.py`
- `import_manager.py`
- `cli.py`
- `ml/ml_base/__main__.py` (dodano komendę `historical`)
- Testy: `test_historical_contracts.py`, `test_historical_checkpoint.py`, `test_historical_retry.py`, `test_historical_solarchive_adapter.py`, `test_historical_pumpdata_adapter.py`, `test_historical_import_manager.py`
- `.gitignore`: dodano `historical_data/`

## 3. Kontrakty i wersjonowanie
- `SCHEMA_VERSION=1`, `CONTRACT_VERSION=1` w contracts.py.
- ImportRequest waliduje zakres dat, limity, tryb sample.
- ImportResult ze statusami (SUCCESS/PARTIAL/NO_DATA/DRY_RUN/RATE_LIMITED/UNAVAILABLE_REQUIRES_PAID_ACCESS/SOURCE_ERROR/CANCELLED).
- Manifest z provenance, checksum, atomowy zapis (tmp+rename).
- Checkpoint: resume, ponowne pobranie uszkodzonego pliku, checksum.

## 4. SolArchive adapter
- describe, check_access (mock), plan (partycje z filtrów, limit max_partitions), fetch_partition (limit bytes), parse_partition (index.json).
- Status NO_DATA/PARTIAL dla brakujących partycji.
- Nie pobiera całego archiwum (max_partitions).

## 5. Pumpdata adapter
- Darmowy tier only (`/free/` prefix); płatne endpointy → `UNAVAILABLE_REQUIRES_PAID_ACCESS`.
- Respektuje limit 300 lookupów/dzień.
- Klasyfikuje 401/402/403/429/5xx.
- Brak wywołań x402/bulk.

## 6. CLI
Komendy: `sources`, `plan`, `sample`, `status`, `verify`. Domyślnie dry_run/plan bez sieci. Uruchamiane przez `python -m ml.ml_base historical ...`. Nie uruchamia się przy starcie bota.

## 7. Testy
Komendy:
- `python -m unittest ml.tests.test_historical_contracts ml.tests.test_historical_checkpoint ml.tests.test_historical_retry ml.tests.test_historical_solarchive_adapter ml.tests.test_historical_pumpdata_adapter ml.tests.test_historical_import_manager` → 27 OK.
- Pełna suita ML: 340 OK (6 skipped). Runtime: 62 OK.
- Wszystkie testy bez internetu i bez płatnych API.

## 8. Live request
Nie wykonano żadnego live requestu w ramach testów. Adaptery zweryfikowane mockami.

## 9. Potwierdzenie braku masowego pobierania
Brak. Importer wymaga jawnego `--allow-network` i limitów.

## 10. Potwierdzenie braku zmian w trading/runtime/LIVE
Nie zmieniono dex_bot.py strategii/execution/risk (poza wcześniejszymi etapami). Importer osobny proces. LIVE nie włączony.

## 11. Ograniczenia
- Pumpdata adapter nie zweryfikowany live (brak zgody użytkownika).
- SolArchive adapter nie pobierał realnych partycji (tylko mock).
- Normalizacja swapów / lifecycle / features / labels — Etapy 2-4.
- Brak zależności DuckDB/Polars/PyArrow (użyto stdlib + json).

## 12. Rekomendacja Etapu 2
Token discovery + protocol coverage: identyfikacja mintów/launchpadów, raport klasyfikacji i pokrycia. Wymaga zatwierdzenia przez użytkownika.
