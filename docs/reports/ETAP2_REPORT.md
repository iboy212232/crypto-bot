# Raport wykonania — Etap 2: False Rejection Analysis

**Repozytorium:** `<worktree>`  
**Commit:** `8e1090a` Etap 2: False Rejection Analysis — obserwacja odrzuconych tokenów  
**Rodzic:** `ca22360` (Etap 1: Rejection Analytics)  
**Data:** 2026-11-19  
**Status:** DONE

---

## 1. Status: DONE

Wszystkie bramki Etapu 2 spełnione. Wszystkie 69 testów przechodzi (34 ogólne + 35 ML). `py_compile` OK, `git diff --check` OK.

---

## 2. Zakres zmian

### Nowe pliki

| Plik | Odpowiedzialność |
|------|-----------------|
| `ml/ml_base/rejection_observer.py` | Klasa `RejectionObserver` — planowanie i wykonywanie obserwacji odrzuconych tokenów w horyzontach 5/15/30/60 min. Niezależny od ścieżki buy/sell. |
| `tests/test_rejection_observer.py` | 12 testów jednostkowych dla modułu obserwatora i warstwy store. |

### Zmienione pliki

| Plik | Zmiany |
|------|--------|
| `ml/ml_base/store.py` | Tabele `rejection_observations` i `rejection_schedule` (migracja addytywna); funkcje `schedule_rejection_observation()`, `get_due_observations()`, `mark_observation_attempt()`, `complete_observation()`, `record_rejection_observation()`, `rejection_observation_report()`, `get_rejection_with_observations()`; stałe statusów obserwacji; naprawa `_build_where()` z obsługą extra params. |
| `dex_bot.py` | Import `schedule_from_rejection`; wywołanie harmonogramowania przy każdym odrzuceniu (cheap_filter, safety, memory_block); inicjalizacja `RejectionObserver` i wywołanie `observer.run_due()` co `TICK_SEC` w pętli głównej. |

---

## 3. Migracje

| Tabela | Kolumny | Wersja schematu | Test na kopii bazy |
|--------|---------|-----------------|-------------------|
| `rejection_observations` | observation_id, rejection_id, mint, pool, horizon_min, observed_at, status, price_usd, liquidity_usd, buys, sells, buyers, sellers, price_change_pct, data_source, data_age_min, metadata_json | addytywna (CREATE TABLE IF NOT EXISTS) | ✓ test_migration_preserves_existing_tables_and_records |
| `rejection_schedule` | schedule_id, rejection_id, mint, pool, horizon_min, due_at, status, attempts, last_error, source, stage, reason_code, dedup_key UNIQUE | addytywna | ✓ |

Migracje są addytywne — nie tracą danych, nie usuwają istniejących tabel. Wszystkie tabele używają `IF NOT EXISTS`.

---

## 4. Testy

| Komenda | Liczba testów | Wynik |
|---------|---------------|-------|
| `./venv/bin/python -m unittest discover -s tests -v` | 34 | OK |
| `./venv/bin/python -m unittest discover -s ml/tests -v` | 35 | OK |
| **Razem** | **69** | **Wszystkie przechodzą** |

Testy Etapu 2 (`tests/test_rejection_observer.py`, 12 testów):

- `test_schedule_creates_four_horizons` — planowanie tworzy 4 horyzonty (5/15/30/60 min)
- `test_schedule_dedup` — ten sam rejection_id nie tworzy duplikatów
- `test_get_due_observations_returns_pending_only` — zwraca tylko pending i nieprzeterminowane
- `test_record_rejection_observation` — zapis wyniku obserwacji (status, cena, płynność, flow, zmiana ceny)
- `test_rejection_observation_report` — raport zgadza się z rekordami (po statusach, horyzontach, UNKNOWN, DATA_UNAVAILABLE)
- `test_get_rejection_with_observations` — pobranie odrzucenia z obserwacjami
- `test_no_buy_sell_in_observer_module` — moduł nie zawiera buy_sol, sell_all, swap, /execute, create_position
- `test_observer_schedule_and_status` — observer.schedule planuje, status zwraca pending
- `test_observer_run_due_with_mocked_fetch` — run_due wykonuje należne obserwacje z mocked fetch
- `test_observer_run_due_no_data_is_data_unavailable` — brak danych = DATA_UNAVAILABLE, nie UNKNOWN ani 0%
- `test_deduplication_prevents_double_schedule` — deduplikacja harmonogramów
- `test_schedule_from_rejection_creates_entries` — funkcja pomocnicza tworzy wpisy

---

## 5. Bezpieczeństwo

| Wymóg | Status | Uzasadnienie |
|-------|--------|--------------|
| `LIVE_MODE` pozostaje `off` | ✓ | Nie zmieniono domyślnego trybu; `.env` nienaruszony |
| Fail-closed dla kontroli bezpieczeństwa | ✓ | Odrzucenia nadal blokują wejście; obserwator tylko obserwuje po czasie |
| Risk Engine nie osłabiony | ✓ | Brak zmian w `_risk_mult()`, `MAX_LIVE_LOSS_SOL`, `LIVE_MAX_OPEN`, `check_entry()` |
| ML nie autoryzuje transakcji | ✓ | Obserwator nie jest powiązany z ML; nie ma dostępu do wykonywania |
| Wyniki obserwatora nie łagodzą filtrów | ✓ | Dokumentowane w kodzie i raporcie; obserwator jest tylko do analizy |
| Brak danych ≠ wartość zero | ✓ | Brak danych od dostawcy = `DATA_UNAVAILABLE`, nie 0% zmiany ceny |
| Brak prawdziwych transakcji | ✓ | Żadnego buy_sol, sell_all, swap, /execute w module obserwatora |

---

## 6. Regresje

Brak regresji w zachowaniu bazowym:

- Cztery strategie (momentum_fast, momentum_slow, dip_after_pump, buy_flow) niezmienione.
- Kryteria wejścia/wyjścia (`cheap_ok`, `entry_signal`, `_manage`, `_close_position`) niezmienione.
- `LIVE_MODE=off` — nie wymaga klucza portfela ani `LIVE_CONFIRM=YES`.
- Wszystkie 45 testów z Etapu 0 i 1 nadal przechodzą (22 ogólne, w tym 12 nowych z Etapu 1).
- 35 testów ML nadal przechodzą bez zmian.

---

## 7. Ryzyka i ograniczenia

| Ryzyko | Opis | Zaradzenie |
|--------|------|------------|
| Brak wiarygodnego źródła danych rynkowych | Obserwator używa GeckoTerminal pools/multi; jeśli niedostępny, obserwacja zwraca `DATA_UNAVAILABLE` | Dane oznaczane jako niedostępne, nie domyslane |
| Obserwacja może nie uchwycić szybkich zmian | Horyzonty 5/15/30/60 min — tokeny mogą zniknąć szybciej | Status `TOKEN_NOT_FOUND` dla braków w providerze |
| Nie można udowodnić false positive na podstawie późniejszego wzrostu ceny | Dokumentowane w kodzie — wynik to "kandydat do przeglądu", nie dowód | Raport nie etykietuje automatycznie jako false rejection |
| Brak market-wide danych | Obserwacja jest token-local (cena, płynność, flow pojedynczego tokena) | Zgodne z roadmapą — Market Regime Detection to Etap 3 |

---

## 8. Rollback

Procedura cofnięcia Etapu 2:

1. `git revert 8e1090a` — cofa wszystkie zmiany kodu (store.py, dex_bot.py, nowe pliki).
2. Tabela `rejection_observations` i `rejection_schedule` pozostaną w bazie SQLite (migracja addytywna, `IF NOT EXISTS`) — nie szkodzą existing funkcjom.
3. Jeśli wymagane całkowite usunięcie tabel: `DROP TABLE IF EXISTS rejection_observations; DROP TABLE IF EXISTS rejection_schedule;` — bezpieczne, bo nie są używane przez inne moduły po wycofaniu kodu.

Etap 1 (Rejection Analytics) pozostaje nienaruszony — jego tabele i funkcje nadal działają.

---

## 9. Następny etap

Gotowe do rozpoczęcia **Etapu 3 — Market Regime Detection** (zależność: Etap 0, można rozpocząć niezależnie od Etapu 2 po jego ukończeniu).

Etap 3 obejmuje:
- Klasyfikator warunków całego rynku (BULLISH, BEARISH, SIDEWAYS, HIGH_VOLATILITY, LOW_LIQUIDITY, UNKNOWN)
- Źródła rynkowe (SOL jako benchmark, opcjonalnie dodatkowe aktywa ekosystemu)
- Wersjonowany snapshot rynku w chwili decyzji (regime_version, timestamp, freshness)
- Brak look-ahead bias; stare/brak danych → UNKNOWN
- Zapis snapshotu reżimu w `decision_audits` (Etap 4 będzie wykorzystywał)

---

## 10. Zgodność z Definicją Ukończenia (roadmapa sekcja 8)

| Kryterium | Status po Etapie 2 |
|-----------|-------------------|
| Wszystkie odrzucenia mają trwały, ustrukturyzowany zapis | ✓ (Etap 1 + Etap 2) |
| Awaria dostawcy odróżniona od potwierdzonego ryzyka | ✓ (reason_code: PROVIDER_UNAVAILABLE vs RISK_FLAG) |
| Odrzucone tokeny można obserwować po czasie bez transakcji | ✓ (Etap 2 — rejection_observer) |
| Obserwator nie wpływa na ścieżkę handlową | ✓ (brak buy/sell w module) |
| Market regime wersjonowany, z UNKNOWN | ⏳ Etap 3 |
| Wyniki strategii rozdzielone według režimu i konta | ⏳ Etap 4 |
| Adaptacja OBSERVE_ONLY / PAPER_ADVISORY | ⏳ Etap 5 |
| Małe próbki nie powodują gwałtownych zmian | ✓ (bramy ML niezmienione) |
| Wszystkie testy regresji przechodzą | ✓ (69/69) |
| Migracje addytywne, bez utraty danych | ✓ |
| LIVE_MODE pozostaje off, brak auto-przełączania | ✓ |
