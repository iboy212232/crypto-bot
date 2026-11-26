# Etap 3 — Market Regime Detection (wykonanie)

**Repo:** <worktree>  
**Branch:** main  
**Commit:** (przed commit)  
**Roadmap:** CryptoBot_Full_Roadmap_OpenCode_Implementation.md, sekcja 5 (Etap 3)  
**Zależność:** Etap 0 (ukończony), może rozpocząć się niezależnie po Etapie 0  
**Data:** 2026-11-19

---

## 1. Status: DONE

Wszystkie bramki Etapu 3 spełnione. Wszystkie testy przechodzą.

---

## 2. Zakres zmian

### Nowe pliki:
- `ml/ml_base/market_regime.py` — klasyfikator reżimu rynku (observation-only)
- `ml/tests/test_market_regime.py` — 13 testów jednostkowych

### Zmienione pliki:
- `dex_bot.py` — import `regime_snapshot_for_audit`, `_fetch_sol_market_data()`, dodanie `market_regime` do `decision_audits` entry_json
- `ml/ml_base/__main__.py` — `status` zawiera `market_regime` (wersja, lista reżimów)

---

## 3. Szczegóły implementacji

### `ml/ml_base/market_regime.py`
- **Klasy reżimów:** BULLISH, BEARISH, SIDEWAYS, HIGH_VOLATILITY, LOW_LIQUIDITY, UNKNOWN
- **Wersja klasyfikatora:** REGIME_VERSION = 1 (do zwiększania przy zmianie logiki)
- **`market_regime(snapshot, now)`** — klasyfikuje na podstawie snapshotu z chwili decyzji:
  - Dane nieaktualne (>15 min) lub brak danych → UNKNOWN (fail-safe)
  - Zmiana ceny >= 5% lub <= -5% → HIGH_VOLATILITY (pierwszeństwo)
  - Zmiana >= +2% → BULLISH
  - Zmiana <= -2% → BEARISH
  - W przeciwnym razie → SIDEWAYS
  - Brak zmiany ceny + brak wolumenu/płynności → LOW_LIQUIDITY
- **`regime_snapshot_for_audit()`** — uproszczony snapshot do decision_audits (JSON-friendly)
- **Brak look-ahead:** klasyfikacja używa wyłącznie danych z `timestamp` w snapshotcie
- **Nie wykonuje transakcji, nie modyfikuje sizingu, nie wpływa na bezpieczeństwo**

### `dex_bot.py`
- Import `regime_snapshot_for_audit` z `ml.ml_base.market_regime` (wrapped w try/except, opcjonalny)
- Nowa funkcja `_fetch_sol_market_data()` — pobiera dane SOL z CoinGecko (best-effort, błędy połykane)
- W `_record_ml_decision()`: dodano pole `"market_regime"` do `decision_audits` entry_json (addytywne, nie zmienia istniejącej struktury)
- `regime_snapshot_for_audit = None` w fallbacku ImportError

### `ml/ml_base/__main__.py`
- `status` zawiera `market_regime` z wersją i listą reżimów

---

## 4. Migracje

Brak zmian schematu SQLite — pole `market_regime` zapisywane jako część JSON w `decision_audits.entry_json` (istniejąca kolumna, addytywne).

Wstecznie kompatybilne: stare rekordy nie mają pola `market_regime`, co jest obsługiwane przez `.get()` w `autopsy_summary()`.

---

## 5. Testy

```
./venv/bin/python -m unittest discover -s tests -v     → 34 testów, OK
./venv/bin/python -m unittest discover -s ml/tests -v  → 48 testów, OK
```

Razem: **82 testów, wszystkie przechodzą.**

Nowe testy w `ml/tests/test_market_regime.py` (13):
- test_bullish_regime — trend wzrostowy → BULLISH
- test_bearish_regime — trend spadkowy → BEARISH
- test_sideways_regime — rynek boczny → SIDEWAYS
- test_high_volatility_regime — wysoka zmienność → HIGH_VOLATILITY
- test_high_volatility_down — zmienność w dół → HIGH_VOLATILITY
- test_unknown_no_data — brak danych → UNKNOWN
- test_unknown_stale_data — stare dane → UNKNOWN
- test_low_liquidity_no_volume — brak danych rynkowych → LOW_LIQUIDITY
- test_deterministic_snapshot — ten sam snapshot = ten sam wynik
- test_regime_version_in_snapshot — wersja klasyfikatora w snapshotcie
- test_all_regimes_defined — wszystkie klasy z roadmapy zdefiniowane
- test_h1_change_used_for_volatility — zmiana 1h brane pod uwagę
- test_no_look_ahead — brak look-ahead, stare dane → UNKNOWN

---

## 6. Bezpieczeństwo

- `LIVE_MODE=off` — nie zmienione
- Brak `LIVE_CONFIRM=YES`
- Brak prawdziwych transakcji, swapów, podpisywania
- Brak klucza portfela, brak środków
- Fail-closed zachowane (brak danych rynkowych = UNKNOWN, nie domyślny korzystny reżim)
- Risk Engine nienaruszony — klasyfikator jest observation-only
- ML nie może autoryzować transakcji ani zmieniać sizingu
- Błedy źródła danych (CoinGecko niedostępne) nie blokują głównego silnika

---

## 7. Regresje

Brak regresji w zachowaniu bazowym. Wszystkie 82 testów przechodzi. `git diff --check` czyste.

---

## 8. Ryzyka i ograniczenia

- `_fetch_sol_market_data()` używa publicznego API CoinGecko — może być ograniczone rate-limitami; w przypadku błędu zwracany jest pusty dict → market_regime = UNKNOWN (fail-safe)
- Brak benchmarków ekosystemu poza SOL (roadmapa dopuszcza dodawanie dopiero gdy stabilne źródło istnieje)
- Klasyfikacja opiera się wyłącznie na zmianie ceny SOL — nie uwzględnia breadth rynku ani korelacji z innymi aktywami
- Market regime jest zapisywane w decision_audits dla paper; nie ma jeszcze raportu strategii × regime (to Etap 4)

---

## 9. Rollback

Usunąć import `regime_snapshot_for_audit` z `dex_bot.py`, usunąć pole `"market_regime"` z `decision_audits` entry_json w `_record_ml_decision()`, usunąć plik `ml/ml_base/market_regime.py` i `ml/tests/test_market_regime.py`, przywrócić `__main__.py` do poprzedniej wersji. Brak zmian schematu SQLite, więc brak migracji do cofnięcia.

---

## 10. Następny etap: Etap 4 — Strategy Performance by Regime

Gotowe do rozpoczęcia. Wymaga:
- Dołączenia snapshotu reżimu do `decision_audits` (już zrobione w Etapie 3)
- Raportowania każdej strategii osobno w każdym reżimie
- Rozdzielenia PAPER i LIVE
- Ostrzeżeń przy małej próbce
