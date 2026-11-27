# Copy Trading — Stage 5 Report (Live adapter, mock only)

**Data:** 2026-11-26
**HEAD przed/po:** `a25d64da98d782cee9c1708c9cbd130ffe0212ca` (bez zmian)
**Status repo:** branch `main`, bez commitów; zmiany opisane poniżej
**Bramka:** **PASSED — LIVE CODE READY / LIVE DISABLED / SIGNER BLOCKED**

## 1. Zakres

Zaimplementowano pełny kontrakt i state machine Live **bez żadnej możliwości realnego wykonania**:

- `ml/ml_base/copy_live.py` (nowy plik):
  - tabela intencji, zamówień, prób wykonania, reconciliations, fillów i stanu modułu (addytywne, `CREATE TABLE IF NOT EXISTS`);
  - `BlockedSigner` — domyślny signer, który **zawsze** odrzuca payload (`BLOCKED_PENDING_KEY_MANAGEMENT`);
  - `MockSigner`, `MockOrderProvider`, `MockSubmitter` — wyłącznie test doubles, bez kluczy, HTTP i podpisów kryptograficznych;
  - `LiveExecutionAdapter.prepare_intent()` i `execute()` z pełną ścieżką:
    `PROPOSED → RISK_APPROVED → QUOTED → SUBMITTED → CONFIRMED`, oraz stany `FAILED`, `EXPIRED`, `UNKNOWN`, `RECONCILIATION_REQUIRED`, `BLOCKED`;
  - idempotencja per `event_id + decision_id` — ponowny startup/re-delivery nie tworzy drugiego zamówienia ani podpisu;
  - walidacja: risk approval, tryb Live, status/świeżość quote, dokładny `amount_raw` i minty, brak `taker`, price impact, kill switch;
  - timeout submittera → `RECONCILIATION_REQUIRED`, **bez retry**; failed → `FAILED`; confirmed → zapis fillu z provenance `LIVE_CONFIRMED`;
  - `reconcile()` porównuje rzeczywisty delta salda z oczekiwaną ilością; brak danych lub niedopasowanie → fail-closed;
  - `LiveKillSwitch` — trwały, backendowy, z audit trail; GUI/ML nie mają do niego dostępu.

- `dex_bot.py`:
  - import adaptera Live i `LiveKillSwitch`;
  - `COPY_LIVE_ENABLED` wymaga **jednocześnie** `COPY_LIVE_ENABLED=YES` i `LIVE_CONFIRM=YES`; domyślnie `False`;
  - `Engine._copy_live` jest tworzony **bez** signera, order providera i submittera; `copy_tick()` go nie wywołuje. Nie ma automatycznego przejścia PAPER → LIVE.

- `jupiter_exec.py` — naprawa istniejącego, krytycznego błędu produkcyjnej ścieżki LIVE:
  - dodano brakujące metody `buy_sol()` i `sell_all()` wywołujące wyłącznie istniejący `swap()`; nie dodają nowego podpisywania, kluczy ani transakcji;
  - `priceImpact` (V2, punkty procentowe) jest teraz czytany z poprawnego pola; przestarzały `priceImpactPct` (ratio) nie jest używany jako procent. Zachowano zgodność ze starszymi testami przez jawny marker `impact_unit='pct_points'` w wycenie.

## 2. Testy

Wszystkie testy Stage 5 są offline i używają wyłącznie mocków.

```bash
PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage5 -q
# Ran 18 tests in 0.410s — OK

PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage1 ml.tests.test_copy_stage2 ml.tests.test_copy_stage3 ml.tests.test_copy_stage4 ml.tests.test_copy_stage5 ml.tests.test_copy_trading ml.tests.test_wallet -q
# Ran 156 tests in 3.395s — OK

PYTHONPATH=. python3 -m unittest discover -s tests -q
# Ran 62 tests, failures=3 — wszystkie pre-existing w tests/test_entry_slippage.py

PYTHONPATH=. python3 -m unittest discover -s ml/tests -q
# Ran 600 tests, errors=1 (pre-existing test_bot_capture KeyError 'pool|momentum_fast'), skipped=6

python3 -m py_compile ml/ml_base/copy_live.py jupiter_exec.py dex_bot.py ml/tests/test_copy_stage5.py
git diff --check
# OK
```

Baseline: `tests` 62/3, `ml/tests` 582/1/6. Po Stage 5: `ml/tests` 600/1/6 — dokładnie 18 nowych testów, zero nowych błędów.

## 3. Bramka i ograniczenia

**Bramka PASSED:** testy mock Live przechodzą; żaden test nie wysyła realnej transakcji; `LIVE_ENABLED` domyślnie wyłączony; signer pozostaje interfejsem z `BLOCKED_PENDING_KEY_MANAGEMENT`.

Pozostaje zablokowane do osobnej, jawnej zgody użytkownika:

1. audytowany mechanizm key management / signer (nie istnieje — nie wolno go tworzyć bez zgody);
2. bezpieczne, ręczne uzbrojenie Live (`COPY_LIVE_ENABLED=YES`, `LIVE_CONFIRM=YES`) i wstrzyknięcie zatwierdzonych providerów;
3. testnet/devnet oraz końcowy health-check Jupiter i reconciliation przed pierwszym realnym swapem.

Nie wykonano żadnego swapu, podpisu, transferu ani realnego zapytania sieciowego. Nie dodano API key, płatnego planu ani sekretów. Nie utworzono commitów.
