# CryptoBot — Raport statusu projektu (2026-11-26)

## 1. Podsumowanie
Repozytorium CryptoBot zostało rozwinięte od audytu do pełnej implementacji Etapów 1-2 specyfikacji „Autonomiczny dobór i adaptacja strategii", Etapu 4 „Strategy Performance by Regime", Predictive Intelligence oraz Etapu 0-1 Historical Meme Market Intelligence (z naprawą 1.1). Wszystkie zmiany wypchnięte na Gitea (branch main).

## 2. Commity (chronologicznie)
- `6ea7da1` docs: update README, project map and issue notes (start)
- `ca61cc6` feat: Etap 1-2 autonomous strategy selection, allocation, optimization, champion/challenger + cleanup
- `e4176ed` feat: Etap 4 strategy performance by regime metrics + report + tests
- `ca15157` feat: Predictive Intelligence extension (uncertainty, probability, lineage) + report
- `3693698` docs: Etap 0 historical meme market intelligence source audit
- `9972689` feat: Etap 1 historical data contracts, adapters, checkpoint, retry, manifest, CLI + tests
- `21eac49` fix: Etap 1.1 repair source adapters, importer, checkpoint, retry, limits, verify
- `167167e` / `e4176ed` (Etap 4) — patrz wyżej

## 3. Zrealizowane etapy

### Etap 1 — Kontrakt i dane (Strategy Contract)
- `ml/ml_base/strategy_contract.py`: StrategyManifest, StrategySignal, ParamSpec, rejestr, walidacja, domyślne manifesty z ARMS.
- DB: `strategy_manifests`, `strategy_signals`. Store: record/get/list.
- Integracja w dex_bot: manifest version + signal per decyzja.

### Etap 2 — Autonomiczny dobór (E2a-E2d)
- E2a: jawne typy decyzji (SELECT_ONE/MULTIPLE/WAIT/BASELINE_FALLBACK/NO_VALID), Portfolio Allocator, limit przełączeń, testy.
- E2b: optymalizacja parametrów (validate/propose/promote/rollback, grid_search), `strategy_config_versions`.
- E2c: Champion/Challenger model registry, bramki fail-closed, promocja atomowa, rollback.
- E2d: nowe tryby (SHADOW/PAPER_AUTONOMOUS/LIVE_GATED), GUI strategy intelligence, test integracyjny.

### Etap 4 — Strategy Performance by Regime
- Metryki: avg_win, avg_loss, profit_factor, expectancy + istniejące.
- CLI status zawiera performance. Raport ETAP4_REPORT.md. Testy (8).

### Predictive Intelligence
- predict.py: uncertainty, probability_positive, interval, downside, lineage.
- train.py: train_classifier (RF + kalibracja isotonic).
- shadow.py/store: lineage w shadow_predictions, shadow_metrics rozszerzone.
- dex_bot: przekazuje reżim.
- Raport + testy (4).

### Historical Data — Etap 0
- Audyt źródeł (SolArchive, Pumpdata, DEX). Raport HISTORICAL_DATA_SOURCE_AUDIT.md z tabelą pokrycia.

### Historical Data — Etap 1 + 1.1
- Pakiet `ml/ml_base/historical/`: kontrakty, manifest, checkpoint, retry, checksum, adaptery SolArchive/Pumpdata, import manager, CLI (sources/plan/sample/status/verify).
- Persistent limit Pumpdata, path safety, global limits, retry integration, verify CLI.
- Raporty: HISTORICAL_DATA_STAGE1_REPORT.md, HISTORICAL_DATA_STAGE1_1_REPAIR_REPORT.md.
- Testy: 30 (offline, mock).

## 4. Testy
- Runtime: 62 OK.
- ML: 343 OK (6 skipped).
- Łącznie: 405 testów, wszystkie zielone.

## 5. Stan runtime
- Bot działa w trybie `quote` (paper + wyceny Jupitera) w tle.
- GUI: http://127.0.0.1:8765 (sekcja „Inteligencja strategii").
- Prerelease: v0.2.0-alpha (tag + release na Gitea).

## 6. Bezpieczeństwo
- ML nie autoryzuje transakcji (can_place_trade=False, RESEARCH_ONLY).
- Risk Engine niezależny; kill switch; fail-closed.
- Brak zmian w _entries/_manage/execution/risk engine poza additive.
- LIVE nie włączony; .env nie commitowany.

## 7. Pozostałe luki
- Brak wytrenowanego modelu (brak danych ≥100 wierszy/50 mintów).
- GUI nie ma dedykowanych widoków Etapu 4 (dane przez CLI/moduł).
- Pumpdata/SolArchive live nie zweryfikowane (brak zgody).
- Normalizacja swapów/lifecycle/features/labels (Etap 2-4 historical) — wymaga zatwierdzenia.
- Backtest engine brak.

## 8. Następne kroki (wymagają zatwierdzenia)
- Mały live smoke test (1 partycja SolArchive / 1 lookup Pumpdata) po osobnej zgodzie.
- Etap 2 historical (token discovery).
- Zebranie danych i trening modelu.
- Dedykowane widoki GUI dla Etapu 4.
