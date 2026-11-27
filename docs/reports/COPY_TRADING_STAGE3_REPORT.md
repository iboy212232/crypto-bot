# Copy Trading — Etap 3: Copy Decision + sizing + centralny Risk Engine

**Data:** 2026-11-26\
**HEAD:** `a25d64da98d782cee9c1708c9cbd130ffe0212ca` (bez zmian)\
**Tryb:** PAPER. LIVE pozostaje wyłączony i zablokowany.\
**Środowisko:** systemowy `python3` 3.15.2 z `requests` (repo `venv/` jest uszkodzony).

## 1. Zakres

Zaimplementowano pełny, audytowalny łańcuch decyzyjny:

```
zdarzenie (copy_events / CopySignal)
  -> plan_copy_size (polityka sizingu, exact raw amount)
  -> JupiterQuoteAdapter (quote-only, bez taker, bez klucza)
  -> CopyDecisionEngine.decide (walidacja quote, wieku, finality, minta)
  -> Engine.authorize_copy_trade (JEDYNY centralny autorytor ryzyka)
  -> copy_decisions + copy_audit_events
```

Nie dodano drugiego risk engine. `CopyDecisionEngine` nie autoryzuje ryzyka i nie
wykonuje transakcji: wywołuje wyłącznie `Engine.authorize_copy_trade`. Brak
authorizera, błąd authorizera, nieznany tryb lub `mode=LIVE` dają fail-closed
`REJECT_RISK`.

## 2. Zmiany w plikach

### `ml/ml_base/copy_trading.py`

- Nowa tabela addytywna `copy_decisions` z unikalnym `event_id`; `decision_id`,
  `signal_id`, `decision`, `mode`, `sizing_policy`, `amount_raw` (TEXT/raw units),
  `quote_id`, `quote_age_ms`, `price_impact_pct`, `risk_approved`, `risk_result`,
  `reason_codes`, `rules_version`, `input_snapshot`, `created_at`.
- Sygnały detektora mają teraz `source_balance_before` / `source_balance_after`
  (pole addytywne; brak wartości = UNKNOWN, nie zgadywanie).
- `CopyDecision` + `record_copy_decision()` + `list_copy_decisions()`; każda
  decyzja (także odrzucenie) jest zapisywana i audytowana. `CopyDecisionEngine.decide()`
  zapisuje wynik; `decide_signals()` zapisuje całą partię idempotentnie.
- `plan_copy_size()` obsługuje `FIXED_AMOUNT`, `SOURCE_RATIO`, `PORTFOLIO_PERCENT`
  i `RISK_BASED`. SELL/REDUCE opiera się na realnej pozycji kopii i proporcji
  z wiarygodnych balance deltas; brak pozycji/proporcji daje `WAIT_FOR_DATA`.
- Decyzje: `COPY_BUY`, `COPY_SELL`, `COPY_PARTIAL_SELL`, `IGNORE`,
  `WAIT_FOR_DATA`, `REJECT_RISK`, `REJECT_STALE`, `REJECT_UNSUPPORTED_EVENT`.
- Walidacja quote: status `OK`/`acceptable`, wiek, dokładny `amount_raw`,
  `input_mint`/`output_mint`, `priceImpact` (percentage points), brak dopasowania
  = `WAIT_FOR_DATA` z reason code.
- Mechanizm nie importuje Keypair/VersionedTransaction i nie ma metod
  `buy_sol`/`sell_all`/`send_transaction`.

### `dex_bot.py`

- Nowe, konserwatywne env (defauly): `COPY_DECISION_ENABLED=true`,
  `COPY_SIZING_POLICY=FIXED_AMOUNT`, `COPY_FIXED_SOL=TRADE_SOL`,
  `COPY_SOURCE_RATIO=0.1`, `COPY_PORTFOLIO_PERCENT=0.05`,
  `COPY_MAX_QUOTE_AGE_SEC=10`,
  `COPY_MAX_PRICE_IMPACT_PCT=MAX_ENTRY_SLIPPAGE_PCT`,
  `COPY_MAX_OPEN_POSITIONS=LIVE_MAX_OPEN`,
  `COPY_MAX_TOTAL_EXPOSURE_SOL=MAX_GLOBAL_EXPOSURE_SOL`,
  `COPY_MIN_SOL_RESERVE=LIVE_MIN_SOL`.
- `Engine.authorize_copy_trade()` — jedyny autorytor ryzyka dla kopii:
  odrzuca LIVE, halt/recovery, twarde limity strat, zbyt duży order, przekroczenie
  ekspozycji, zbyt dużo otwartych pozycji, istniejącą pozycję w tym samym mincie
  przy BUY, zbyt stary quote, zbyt wysoki price impact, niespójne minta i
  niewystarczający SOL (tylko gdy istnieje executor).
- `Engine.__init__` tworzy `CopyDecisionEngine` z własną, bound metodą autoryzacji.
- `copy_tick()` po atomickim zapisie zdarzenia wywołuje decyzje przez
  `JupiterQuoteAdapter` (quote-only) i zapisuje wyniki w `_copy_last_decisions`.
  Nie dodano żadnej ścieżki wykonania/signingu.

### `ml/tests/test_copy_stage3.py`

17 offline testów: autoryzacja, audytowalność, idempotencja, pause, LIVE,
stale/unsupported, jakość quote, wszystkie polityki sizingu, partial/full SELL,
oraz testy `Engine.authorize_copy_trade` i braku signera.

## 3. Weryfikacja

```
python3 -m py_compile ml/ml_base/copy_trading.py dex_bot.py
PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage1 ml.tests.test_copy_stage2 \
  ml.tests.test_copy_stage3 ml.tests.test_copy_trading ml.tests.test_wallet -q
# Ran 123 tests in 3.010s — OK

PYTHONPATH=. python3 -m unittest discover -s tests -q
# Ran 62 tests, failures=3 (wszystkie pre-existing tests/test_entry_slippage.py)

PYTHONPATH=. python3 -m unittest discover -s ml/tests -q
# Ran 567 tests (550 baseline + 17 nowych), errors=1 (pre-existing
# test_bot_capture KeyError 'pool|momentum_fast'), skipped=6
```

`git diff --check` — czysty. Bazeline: 62/3 oraz 550/1/6 — brak nowych regresji.

## 4. Bramka etapu

**PASSED.** Wszystkie decyzje są zapisywane z powodami i wynikiem Risk Engine.
Nie istnieje ścieżka kopiowania omijająca `Engine.authorize_copy_trade`. Nie
wykonano żadnego swapu, podpisu, transferu ani prawdziwego zapytania HTTP.
LIVE pozostaje zablokowany.

## 5. Pozostałe ograniczenia

- Nie ma jeszcze Paper fill ledgeru ani Live adaptera (Etap 4/5). Decyzje
  `COPY_BUY`/`COPY_SELL` są obecnie jedynie autoryzowanymi intencjami.
- `SOURCE_RATIO` wymaga wiarygodnego `amount_usd` oraz `sol_usd`;
  `PORTFOLIO_PERCENT` wymaga skonfigurowanego kapitału kopii;
  `RISK_BASED` wymaga budgetu ryzyka. Brak danych = `WAIT_FOR_DATA`.
- Paper/Live statistic separation zostanie domknięta w Etapie 4.
