# Copy Trading — Test Matrix

**Data:** 2026-11-26
**HEAD:** `a25d64da98d782cee9c1708c9cbd130ffe0212ca` (przed i po, bez commitów)
**Python:** systemowy `python3` 3.15.2 (repo `venv/` jest uszkodzony — brak pip/requests)
**Wszystkie testy nowe są offline. Żaden nie wykonuje swapu, podpisu, transferu
ani realnego zapytania sieciowego.**

---

## 1. Baseline vs final

| Suite | Baseline | Po etapie 1 | 2 | 3 | 4 | 5 | Final (7) |
|---|---|---|---|---|---|---|---|
| `tests/` | 62 / 3 fail | 62 / 3 | 62 / 3 | 62 / 3 | 62 / 3 | 62 / 3 | **62 / 3** |
| `ml/tests/` | 515 / 1 err, 6 skip | 534 / 1 | 550 / 1 | 567 / 1 | 582 / 1 | 600 / 1 | **614 / 1, 6 skip** |

Nowe testy: 19 + 16 + 17 + 15 + 18 + 14 = **99**. 515 + 99 = 614 ✔
Jedyny error i 3 failure istniały przed rozpoczęciem prac — brak nowych regresji.

**Pre-existing (nie nasze):**

- `tests/test_entry_slippage.py` — 3 failures.
- `ml/tests/test_bot_capture.py::BotCaptureTests::
  test_accepted_paper_entry_records_and_persists_its_decision_id` —
  `KeyError: 'pool|momentum_fast'`.

---

## 2. Pełne komendy i wyniki (final)

```bash
cd <repo>

python3 -m py_compile dex_bot.py jupiter_exec.py gui/app.py \
  ml/ml_base/copy_trading.py ml/ml_base/wallet.py ml/ml_base/jupiter_quote.py \
  ml/ml_base/copy_paper.py ml/ml_base/copy_live.py
# OK

PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage1 \
  ml.tests.test_copy_stage2 ml.tests.test_copy_stage3 ml.tests.test_copy_stage4 \
  ml.tests.test_copy_stage5 ml.tests.test_copy_stage6 \
  ml.tests.test_copy_trading ml.tests.test_wallet -q
# Ran 170 tests — OK

PYTHONPATH=. python3 -m unittest discover -s tests -q
# Ran 62 tests in ~0.14s — FAILED (failures=3, all pre-existing)

PYTHONPATH=. python3 -m unittest discover -s ml/tests -q
# Ran 614 tests in ~9.2s — FAILED (errors=1 pre-existing, skipped=6)

git diff --check
# OK (no output)
```

---

## 3. Macierz pokrycia wymagań

| Wymaganie | Testy | Potwierdzenie |
|---|---|---|
| Pierwszy snapshot nie daje fałszywego BUY | stage1: first observation | 0 sygnałów przy `previous=None` |
| Provider failure → brak baseline/sygnału | stage1: provider failure, unavailable | `data_quality=UNAVAILABLE`, `wallet_baselines` puste |
| Finality / source gap fail-closed | stage1: finality, gap, failed sigs | brak zdarzeń dla `processed`/`pending` |
| Częściowy i pełny SELL | stage1: partial/full sell, stage4: partial/full | poprawne `REDUCE`/`CLOSE`, pozycja domykana |
| Restart bez duplikatów | stage1: replay idempotent, crash rollback; stage5: restart | jedno `event_id`, jedna transakcja, brak drugiego podpisu |
| Dedup / checkpoint | stage1: checkpoint held, replay | checkpoint nie idzie dalej niż niepotwierdzone zdarzenie |
| Quote-only Jupiter | stage2 (16 testów) | endpoint `/order`, brak `taker`, brak klucza, brak metody `swap`/`execute` |
| Exact mint/amount + age + impact | stage2, stage3, stage4, stage5 | `QUOTE_MISMATCH`, `STALE_QUOTE`, `PRICE_IMPACT_TOO_HIGH` |
| Brak quote → brak fillu | stage2, stage3, stage4 | `WAIT_FOR_DATA` / `NO_FILL` / `EXIT_BLOCKED` |
| Rate limit 0.5 RPS / 30/60s | stage2: limiter, coalescing | fake clock, brak realsleepów |
| Jeden autorytet ryzyka | stage3 (17 testów) | `risk_authorizer` wywołany tylko po gate'ach; `LIVE → REJECT_RISK` |
| Sizing / saldo / ekspozycja | stage3 | `Engine.authorize_copy_trade` odrzuca przy limitach |
| PAPER realistyczny i odtwarzalny | stage4 (15 testów) | fees + slippage + latency w fillu, `PAPER_SIMULATED`, restart |
| PnL netto | stage4 | `realized_net_pnl_sol` z gross − fees − slippage |
| Live state machine | stage5 (18 testów) | `PROPOSED→…→CONFIRMED`, `FAILED`, `RECONCILIATION_REQUIRED` |
| Live idempotencja / timeout / reconcile | stage5 | brak retry po timeout, mismatch → fail-closed, brak fillu przy failed |
| Signer odizolowany | stage5 | `BlockedSigner`; test source-scan: brak `Keypair`/`requests.post`/`execute` |
| GUI nie uzbraja Live | stage6 (14 testów) | `POST` z `enable_live` → 400; `can_enable_live=false`; EMERGENCY nie do cichego resetu |
| Brak sekretów / prawdziwych transakcji | stage2, 4, 5, 6 | source-scan; mocki; brak klucza w payloadach |
| Migracje addytywne | stage1, 2, 4, 5 | `CREATE IF NOT EXISTS`, `ALTER ... ADD COLUMN`, brak delete/reset |

---

## 4. Testy etapowe — szczegóły

| Plik | Liczba | Zakres |
|---|---|---|
| `ml/tests/test_copy_stage1.py` | 19 | detekcja, quality/finality, atomowość, checkpoint, migracje legacy |
| `ml/tests/test_copy_stage2.py` | 16 | quote parser, 429/503/timeout, cache, rate limit, coalescing, persistence |
| `ml/tests/test_copy_stage3.py` | 17 | plan sizing, decyzje, audyt, odrzucenie LIVE, persistence failure |
| `ml/tests/test_copy_stage4.py` | 15 | fill BUY/SELL, replay, PnL, restart, EXIT_BLOCKED, source-scan |
| `ml/tests/test_copy_stage5.py` | 18 | BlockedSigner, mocks, idempotencja, kill switch, reconcile, wrappery `buy_sol`/`sell_all` |
| `ml/tests/test_copy_stage6.py` | 14 | status modułu/portfela, metryki bez fake, GET payload, POST controls, CSRF |

---

## 5. Uwagi

- Testy GUI nie uruchamiają serwera HTTP — wywołują metody handlera na
  prostym double zapisującym odpowiedzi w pamięci.
- Testy Live używają wyłącznie `MockSigner`, `MockOrderProvider`, `MockSubmitter`;
  nie ma w nich żadnego klucza, podpisu kryptograficznego ani HTTP.
- Jedyny error w `ml/tests` jest identyczny jak w baseline i dotyczy starego
  testu `test_bot_capture`, niezwiązanego z Copy Trading.
