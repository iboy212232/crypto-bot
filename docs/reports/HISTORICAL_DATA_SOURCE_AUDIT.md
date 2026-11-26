# CryptoBot — Etap 0: Audyt źródeł danych historycznych (memecoiny Solana)

**Typ:** audyt i plan (bez zmian w kodzie, bez masowego pobierania).  
**Data:** 2026-11-26  
**Zakres:** SolArchive + Pumpdata.fun + alternatywy DEX/launchpady.  
**Trading:** bez zmian — PAPER/LIVE, strategie, risk engine, execution nietknięte.

---

## 1. Audyt repozytorium (stan wyjściowy)

Istniejące moduły ML (nie duplikować):
- `ml/ml_base/features.py`, `schema.py` (SCHEMA_VERSION=2, 15 cech numerycznych + 3 kategoryczne).
- `ml/ml_base/store.py` (decisions, audits, rejections, shadow, model registry, adaptive).
- `ml/ml_base/train.py`, `predict.py`, `shadow.py`, `evaluation.py`, `model_registry.py`.
- `ml/ml_base/market_regime.py`, `strategy_performance.py`.
- `ml/ml_base/onchain.py`, `wallet.py`, `copy_trading.py` (Stage 9-11).
- `dex_bot.py` (Engine, ARMS, LiveSource) — nie modyfikować ścieżek handlowych.

Brak modułu historycznego datasetu. `ml/data/` zawiera tylko `ml_events.sqlite3` (runtime ML). Brak `historical_data/`. Brak zależności DuckDB/Polars/PyArrow (tylko pandas/numpy/sklearn/joblib). `.gitignore` już ignoruje `ml/data/`, `ml/models/`, `archives/`.

---

## 2. Źródła — weryfikacja

### 2.1 SolArchive (https://solarchive.org/)

**Dostępność (z weryfikacji strony):**
- **Transakcje:** tylko 2020-10 … 2022-03 ORAZ 2025-11, 2025-12. Pozostałe miesiące: brak transakcji (✓ Accounts, ✓ Tokens).
- **Accounts:** 2020-10 … 2025-12 (pełne).
- **Tokens:** 2020-10 … 2025-12 (pełne).
- Licencja: CC-BY-4.0 (atrybucja wymagana).
- Format: Parquet, partycjonowanie dzienne (txs) / miesięczne (accounts, tokens). Indeksy `index.json` per partycja. Brak klucza/API.
- Rozmiar: kompletny archiwum >700 TB; listopad 2025 >4 TB. Opóźnienie ~2 tygodnie.
- Typy danych: txs (signature, fee, balance_changes, pre/post token balances, log_messages, compute units), accounts (snapshots), tokens (metadata, creators, mutability).
- Brak danych przed 2020-10 (genesis → 2020-09: "No data").

**Wniosek:** SolArchive jest źródłem surowych transakcji tylko dla wąskich okien (2020-10..2022-03, 2025-11..2025-12). Dla 2022-04..2025-10 dostępne są tylko snapshoty accounts/tokens (bez pełnej historii tx). To jest **coverage_gap** dla transakcji w tych miesiącach.

### 2.2 Pumpdata.fun (https://pumpdata.fun/)

- Pokrycie: Pump.fun od pierwszego dnia (styczeń 2024) do dziś. 11.39 B transakcji, 25.4 M mintów, 15.18 B balance changes, 5.11 B failed trades (zachowane), 354 K graduations, 7.89 M deployerów, 101.9 M walletów.
- API: `/free/` (300 lookupów/dzień, bez klucza), potem $0.005–$0.01 za call (x402, USDC). Bulk Parquet przez formularz/quote (płatne). MCP server dostępny.
- Metodologia: dane czytane z własnego ledgera (nie indexer), failed trades zachowane. Wyłączenia: część transakcji w pulach Raydium po migracji, tokeny z innych launchpadów.
- Licencja/koszty: per-call lub bulk quote (kontakt). Nie darmowe hurtowo.
- **Wniosek:** najlepsze źródło dla Pump.fun (2024→), ale wymaga płatności dla bulk. Darmowy zakres: 300 lookupów/dzień — za mało na masowy import. To jest **GAP** dla hurtowego dostępu bez kosztów.

### 2.3 Inne protokoły / źródła

- Raydium/Orca/Meteora: brak darmowego, kompletnego archiwum historycznego. SolArchive accounts/tokens może pośrednio ujawnić pule, ale bez transakcji dla większości okresów.
- Jupiter: agregator/trasowanie, nie archiwum.
- Bitquery: płatne, nie weryfikowano.

**Wniosek:** dla 2022-04..2025-10 brak darmowego źródła transakcji. Dla 2020-10..2022-03 SolArchive wystarcza. Dla 2024→ Pumpdata (płatne) lub SolArchive tx (tylko 2025-11/12).

---

## 3. Tabela pokrycia (year/month × source × dataset)

| Okres | SolArchive txs | SolArchive accounts/tokens | Pumpdata (Pump.fun) | Inne DEX/launchpad | Status |
|---|---|---|---|---|---|
| 2020-01..09 | GAP | GAP | N/A (Pump.fun nie istniał) | GAP | GAP |
| 2020-10..12 | COMPLETE | COMPLETE | N/A | PARTIAL (inne launchpady niezweryfikowane) | PARTIAL |
| 2021-01..12 | COMPLETE | COMPLETE | N/A | PARTIAL | PARTIAL |
| 2022-01..03 | COMPLETE | COMPLETE | N/A | PARTIAL | PARTIAL |
| 2022-04..12 | GAP (tx) | COMPLETE | N/A | GAP | GAP |
| 2023-01..12 | GAP (tx) | COMPLETE | N/A (Pump.fun od 2024) | GAP | GAP |
| 2024-01..10 | GAP (tx) | COMPLETE | PARTIAL/Paid (bulk) | GAP | GAP/PARTIAL |
| 2024-11..12 | GAP (tx) | COMPLETE | PARTIAL/Paid | GAP | GAP/PARTIAL |
| 2025-01..10 | GAP (tx) | COMPLETE | PARTIAL/Paid | GAP | GAP/PARTIAL |
| 2025-11..12 | COMPLETE | COMPLETE | PARTIAL/Paid | GAP | PARTIAL |

Legenda: COMPLETE = dostępne darmowo; PARTIAL = częściowe/płatne; GAP = brak darmowego źródła; N/A = nie dotyczy.

---

## 4. Szacunkowy rozmiar i czas importu

- SolArchive txs dla jednego dnia (np. 2025-11-01): wiele plików Parquet, typowo setki MB–GB per dzień. Listopad 2025 >4 TB.
- Dla okresu z transakcjami (2020-10..2022-03 ≈ 18 miesięcy + 2025-11/12): selektywny import tylko zidentyfikowanych mintów/pul znacząco redukuje rozmiar, ale wymaga najpierw token discovery.
- Transfer: zależny od łącza; przy selektywnym imporcie ~dziesiątki GB dla okresu z tx.
- Czas: dni–tygodnie przy limitach przepustowości i retry (429). Nie uruchamiać automatycznie przy starcie bota.
- Storage: Parquet na dysku; konfigurowalna ścieżka `CRYPTBOT_HISTORICAL_DATA_DIR`. Nie commitować do Git.

---

## 5. Brakujące źródła

1. Transakcje dla 2022-04..2025-10 (GAP) — brak darmowego, publicznego źródła.
2. Pumpdata bulk — płatne (quote form / kontakt). Darmowy zakres 300 lookupów/dzień.
3. Raydium/Orca/Meteora — brak kompletnego archiwum; wymaga adapterów lub RPC.
4. Starsze launchpady (przed Pump.fun) — niezweryfikowane.
5. Cena USD w chwili zdarzenia — często brak; wymaga rekonstrukcji lub oznaczenia null.

---

## 6. Rekomendacja kolejności implementacji

1. **Etap 0 (ten raport)** — audyt i plan. Bez masowego downloadu, bez zmian w kodzie runtime.
2. **Etap 1** — data contracts + source adapters (SolArchive adapter, Pumpdata adapter w ramach legalnego/publicznego dostępu), checkpointing, retry, checksum, małe fixture tests.
3. **Etap 2** — token discovery + protocol coverage (identyfikacja mintów/launchpadów, raport klasyfikacji i pokrycia).
4. **Etap 3** — normalization + lifecycle reconstruction (swaps, pools, migrations, dedup, reconciliation).
5. **Etap 4** — features + labels (point-in-time snapshots, target horizons, leakage tests, dataset card).
6. **Etap 5** — ML integration (eksport do istniejącego ML, trening eksperymentalny, OOS, bez auto-promocji, bez wpływu na trading).

Każdy etap: osobny raport i testy. Nie scalać w jeden commit.

---

## 7. Pliki, które byłyby tworzone/zmieniane w kolejnych etapach

Nowe (proponowane, nie tworzyć teraz bez zatwierdzenia):
- `historical_data/` (raw/normalized/enriched/features/labels/quality/exports) — poza Git.
- `ml/ml_base/historical/` — adaptery źródeł, normalizacja, lifecycle, features, labels, export (nowe moduły, nie duplikujące istniejących).
- `ml/ml_base/historical_manifest.py` — provenance, checksum, dataset version.
- CLI/worker do importu (osobny proces, nie przy starcie bota).
- Testy: `ml/tests/test_historical_*.py`.
- Raporty: `SOURCE_COVERAGE.md`, `DATA_QUALITY_REPORT.md`, `TOKEN_UNIVERSE_REPORT.md`, `LIFECYCLE_COVERAGE_REPORT.md`, `DATASET_CARD.md`.

Zmiany w istniejących (addytywne, po audycie):
- `ml/ml_base/schema.py` — ewentualne rozszerzenie kontraktu cech (nowa wersja schematu, nie nadpisywanie).
- `ml/ml_base/store.py` / `train.py` — adapter eksportu datasetu do formatu treningowego.
- `.env.example` — `CRYPTBOT_HISTORICAL_DATA_DIR`.
- `PROJECT_MAP.md`, `README.md` — dokumentacja.

Nie zmieniać: `dex_bot.py` (strategie/execution/risk), `_entries()`, `_manage()`, `jupiter_exec.py`, `.env`, sekretów, konfiguracji LIVE.

---

## 8. Bezpieczeństwo i granice

- Importer nie uruchamia się automatycznie przy starcie bota.
- Brak kluczy RPC/X wymaganych; publiczne źródła preferowane.
- Brak zmian w risk engine i execution.
- LIVE pozostaje read-only/wyłączony zgodnie z obecnym kontraktem.
- Awaria importera nie blokuje runtime bota.
- Dane historyczne nie autoryzują transakcji; Predictive Intelligence pozostaje `RESEARCH_ONLY`, `can_place_trade=False`.

---

## 9. Wniosek

Etap 0 (audyt) wykonany. Brak masowego pobierania i brak zmian w kodzie runtime. Główne luki: brak darmowych transakcji dla 2022-04..2025-10 (GAP), płatny bulk Pumpdata, brak kompletnego archiwum DEX. Rekomendacja: rozpocząć od Etapu 1 (data contracts + source adapters) po zatwierdzeniu tego raportu przez użytkownika.
