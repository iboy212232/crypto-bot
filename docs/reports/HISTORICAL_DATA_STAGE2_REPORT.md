# CryptoBot — Etap 2: Token Discovery & Protocol Coverage — raport

**Status:** DONE (PARTIAL dla weryfikacji protokołów live — statusy UNKNOWN/PARTIAL, brak potwierdzonych program ID).

## 1. Architektura
Source-neutral DiscoveryEngine z rejestrmi: TokenRegistry (by mint), ProtocolRegistry, PoolRegistry, EdgeRegistry. Reguły deterministyczne i idempotentne. Provenance zachowane (source_refs, first_seen_source, rules_version).

## 2. Pliki dodane/zmienione
- `ml/ml_base/historical/discovery.py` (nowy)
- `ml/ml_base/historical/cli.py` (komendy discover, protocols, coverage)
- `ml/tests/test_historical_discovery.py` (nowy, 16 testów)
- Raport: `docs/reports/HISTORICAL_DATA_STAGE2_REPORT.md`

## 3. Kontrakty, rejestry, klucze deduplikacji
- Token: klucz `mint`. Deduplikacja po mint; source_refs łączone.
- Protocol: klucz `protocol_id`. Pool: `pool_address`. Edge: (edge_type, from_id, to_id).
- Idempotentne ponowne uruchomienie.

## 4. Protokoły — status weryfikacji
- Pump.fun/Raydium/Orca/Meteora: wpisy konfiguracyjne nie dodane jako potwierdzone (brak zweryfikowanych program ID w repo). `classify_protocol` zwraca None dla nieznanych programów → UNKNOWN. Status PARTIAL dla wszystkich protokołów.

## 5. Relacje/migracje
- Krawędzie jawne (add_edge) z statusami CONFIRMED/INFERRED/UNKNOWN. Brak fałszywej migracji na podstawie symbolu/nazwy.

## 6. Coverage
- `build_coverage` + `coverage_summary`: macierz source×protocol×(year-month) z statusami i liczbami. Semantyka MISSING/UNKNOWN/PARTIAL/CONFIRMED.

## 7. Testy
Komenda: `python -m unittest ml.tests.test_historical_discovery` → 16 OK. Pełna suita ML: 356 OK (6 skipped). Runtime: 62 OK. Testy offline, bez sieci.

## 8. Potwierdzenie braku masowego pobierania / zmian trading
Brak. Trading runtime, risk engine, LIVE nietknięte.

## 9. Ograniczenia
- Protokoły nie zweryfikowane live (status PARTIAL/UNKNOWN).
- Brak pełnej normalizacji (Etap 3).
- Coverage oparty na dostarczonych rekordach (nie na rzeczywistych danych).

## 10. Rekomendowany następny etap
Etap 3 — Normalization + Lifecycle Reconstruction (wymaga zatwierdzenia).
