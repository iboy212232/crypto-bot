# Copy Trading — Etap 1: event correctness i persistence

**Status:** ZALICZONY (bramka Etapu 1)
**Data:** 2026-11-26
**HEAD wyjściowy:** `a25d64da98d782cee9c1708c9cbd130ffe0212ca`

## Co zaimplementowano

- **`ml/ml_base/wallet.py`**
  - jawna jakość danych (`OK` / `DEGRADED` / `UNAVAILABLE`) i finality w wyniku RPC;
  - `getSignaturesForAddress` z `commitment=confirmed`, filtrowanie `err` oraz
    `confirmationStatus` (odrzucone `processed`/`pending`);
  - deterministyczny `snapshot_digest`;
  - `latest_wallet_snapshot()` pomija snapshoty `UNAVAILABLE`;
  - `_insert_wallet_snapshot()` umożliwia zapis w ramach transakcji wywołującego
    i zapisuje baseline tylko z danych `OK`.
- **`ml/ml_base/copy_trading.py`**
  - kanoniczny event (`event_id`, typ, minty, raw amounts, finality, quality,
    reason codes, normalizer version) w nowej tabeli `copy_events`;
  - `copy_module_state` (checkpoint) i `copy_audit_events`;
  - inkrementalna migracja `copy_signals` (bez UNIQUE na starym `dedup_key`,
    UNIQUE tylko na nowym `event_id`);
  - wykrywanie partial BUY / REDUCE / CLOSE z delt sald; transfery nadal
    nie są BUY/SELL; brak kwoty = `token_amount=NULL`, nigdy zgadywanie;
  - fail-closed na `UNAVAILABLE`, `DEGRADED`, nieznaną finality, stary event
    i przerwę w danych;
  - `record_copy_batch()` — atomowy zapis sygnałów, eventów, snapshotu, audytu
    i checkpointu; `mark_copied` używa persistence id (replay bezpieczny);
  - `check_wallet_atomic()` jako nowy punkt wejścia produkcyjnego.
- **`dex_bot.py`** — wyłącznie `copy_tick()`: trwały `WalletTracker`,
  `check_wallet_atomic()`, konfigurowalne `COPY_MAX_EVENT_AGE_SEC=60`
  i `COPY_MAX_SNAPSHOT_GAP_SEC=900`, poprawiony komentarz `COPY_AUTO_COPY=YES`.
- **`ml/tests/test_copy_stage1.py`** — 19 offline testów (baseline, provider
  failure, finality, partial sells, replay, crash, migracja).

## Weryfikacja

| Komenda | Wynik |
|---|---|
| `python3 -m py_compile dex_bot.py ml/ml_base/copy_trading.py ml/ml_base/wallet.py ml/tests/test_copy_stage1.py` | OK |
| `PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage1 ml.tests.test_copy_trading ml.tests.test_wallet` | Ran 90, OK |
| `PYTHONPATH=. python3 -m unittest discover -s tests` | Ran 62, failures=3 (wszystkie pre-existing w `tests/test_entry_slippage.py`) |
| `PYTHONPATH=. python3 -m unittest discover -s ml/tests` | Ran 534, errors=1 (pre-existing `test_bot_capture`), skipped=6 |
| `git diff --check` | OK |

Baseline: 62 testów / 3 faili oraz 515 testów / 1 error / 6 skipów.
Po Etapie 1: 62 / 3 faili oraz 534 (515 + 19 nowych) / 1 error / 6 skipów.
**Nowych regresji nie ma.** Repo `venv` jest uszkodzony (Python 3.15.2,
brak `requests`) — użyto systemowego `python3`.

## Bramka

- restart/idempotencja: `test_replay_is_idempotent` — jeden sygnał i jeden event
  po dwukrotnym dostarczeniu tego samego snapshotu;
- crash między eventem a checkpointem: transakcja wycofywana, zero częściowych
  zapisów;
- finality i source gaps: testy odrzucenia `UNAVAILABLE`, `DEGRADED`,
  `FINALITY_UNKNOWN`, starego eventu i przerwy w danych;
- brak fałszywych BUY/SELL: testy baseline, transferu i braku zmian.

Nie wykonano żadnego swapu, podpisu ani transferu. LIVE pozostaje wyłączony.
