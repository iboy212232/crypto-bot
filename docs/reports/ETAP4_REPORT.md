# CryptoBot — Etap 4: Strategy Performance by Regime — raport

**Status:** DONE (PARTIAL dla GUI/CLI — analityka dostępna przez moduł i CLI status).

## 1. Audyt stanu zastanego
Już istniały: `market_regime.py` (klasyfikator 6 reżimów), `strategy_performance.py` (agregacja per strategia×reżim, PAPER/LIVE split, coverage, small sample), `store.py` (audyty z regime), `rejection_observer.py`. Brakowało: metryk avg win/loss, profit factor, expectancy; CLI status nie pokazywał performance; brak testów scenariuszy (UNKNOWN vs NOT_RECORDED, small sample, no results).

## 2. Zmiany
- `ml/ml_base/strategy_performance.py`: dodano `avg_win_pct`, `avg_loss_pct`, `average_win`, `average_loss`, `profit_factor`, `expectancy` w `_aggregate`.
- `ml/ml_base/__main__.py`: status zawiera `strategy_performance`.
- Testy: `ml/tests/test_etap4_strategy_performance.py` (nowy).

## 3. Przepływ danych
decision-time regime snapshot → `record_entry_audit(..., regime=...)` → paper close → `record_exit_audit` → `strategy_performance_by_regime` agreguje po `decision_audits` × `decisions`, reżim z chwili decyzji (bez backfillu).

## 4. Metryki
trades, labeled_trades, win_rate, mean/median net, avg_win, avg_loss, profit_factor, expectancy, max_drawdown (z sekwencji zamknięć), exit reasons, mints, small_sample flag, coverage ratio.

## 5. UNKNOWN vs NOT_RECORDED
`UNKNOWN` = klasyfikator działał, ale brak świeżych danych. `NOT_RECORDED` = audyt bez zapisanego reżimu. Oba zachowywane, nie zamieniane.

## 6. Małe próbki
Próg `MIN_SAMPLE_SIZE_DEFAULT=5`; próbka poniżej progu oznaczona `small_sample=True` z warningiem; surowe dane zachowane.

## 7. Migracje
Brak nowych migracji (addytywne pola metryk są obliczane w locie).

## 8. Testy
Komenda: `python -m unittest ml.tests.test_etap4_strategy_performance` → OK. Pełna suita ML: 319 testów OK (6 skipped). Runtime: 62 OK.

## 9. Granice bezpieczeństwa
Moduł jest reporting-only: nie wywołuje buy/sell/swap, nie zmienia ryzyka/sizingu, nie wpływa na `_entries()`/`_manage()`. LIVE tylko odczyt, oddzielone od PAPER.

## 10. Ograniczenia
GUI nie ma dedykowanego widoku Etapu 4 (dane dostępne przez CLI i moduł). Profit factor = None gdy brak strat (nieskończony), nie zero.

## 11. Rollback
Zmiany addytywne; cofnąć commit i przywrócić poprzednią wersję modułu.

## 12. Następny etap
Etap 5 — Portfolio Allocator / autonomiczna alokacja (już częściowo w Etapie 2).
