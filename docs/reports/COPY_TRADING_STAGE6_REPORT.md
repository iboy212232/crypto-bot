# Copy Trading — Stage 6 Report (GUI/API observability)

**Data:** 2026-11-26
**HEAD:** `a25d64da98d782cee9c1708c9cbd130ffe0212ca` (bez zmian)
**Bramka:** **PASSED — READ-ONLY OBSERVABILITY / GUI CANNOT ENABLE LIVE**

## 1. Zakres

Rozszerzono istniejący panel WWW (`gui/app.py`) i warstwę backendową
(`ml/ml_base/copy_trading.py`) wyłącznie o obserwowalność i bezpieczne
kontrolki. Nie dodano nowego GUI, nowego silnika ani nowego API handlowego.

### Backend (`ml/ml_base/copy_trading.py`)

- `get_copy_module_status()` — stan modułu z `copy_module_state`; brak wpisu =
  `DEGRADED` (fail-closed, nie zakładamy że wszystko działa).
- `set_copy_module_status()` — `ACTIVE | PAUSED | DEGRADED | EMERGENCY`,
  każda zmiana audytowana w `copy_audit_events`. Przejście z `EMERGENCY` do
  `ACTIVE` jest **zablokowane** — wymaga jawnego resetu po stronie backendu.
- `set_copy_wallet_status()` — wstrzymanie/wznowienie portfela z listy obserwowanej
  (tylko adres publiczny). Walidacja adresu i audyt zmiany.
- `copy_observability_snapshot()` — deterministyczne metryki z istniejących
  tabel: liczba zdarzeń, sygnałów, decyzje i powody, duplikaty zablokowane.
  Metryki których nie da się uczciwie policzyć offline (`source_events_lag_sec`,
  `quote_stale_rate`, `provider_error_rate`) są zwracane jako `None`, a nie
  jako zerowe „fałszywe" wartości. Liczba niezgodności reconciliations jest
  czytana z `copy_live_reconciliations` gdy tabela istnieje, inaczej `None`.

### GUI / API (`gui/app.py`)

- `GET /api/copy_trading` — pełny, tylko-do-odczytu snapshot:
  `module_status`, `mode=PAPER`, `live_status`, dane PAPER (pozycje, filli,
  podsumowanie), decyzje, stan Jupiter quote-only, metryki, opóźnienie
  ostatniego zdarzenia oraz `controls.can_enable_live=False`.
- `POST /api/copy_controls` — z istniejącym auth + CSRF (`X-GUI: 1`):
  `pause_module`, `resume_module`, `emergency_stop`, `pause_wallet`,
  `resume_wallet`, `kill_live`. Każda akcja jest audytowana po stronie backendu.
  **Każda akcja zawierająca `live` poza `kill_live` jest odrzucana kodem 400**
  — GUI/API nie mają żadnej ścieżki uzbrojenia Live ani przekazania klucza.
- Widok Copy trading: status modułu/trybu/Live, metryki i przyciski kontrolne.
  Bez przycisku „enable live".

## 2. Testy

`ml/tests/test_copy_stage6.py` — 14 testów offline, bez socketów, bez
podpisywania i bez czytania kluczy. Handlery HTTP są wywoływane na lekkim
double z pamięci; payload jest testowany z mockami zewnętrznych adapterów.

```bash
PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage6 -q
# Ran 14 tests — OK

PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage1 ... ml.tests.test_copy_stage6 \
  ml.tests.test_copy_trading ml.tests.test_wallet -q
# Ran 170 tests — OK

PYTHONPATH=. python3 -m unittest discover -s tests -q
# Ran 62 tests, failures=3 (wszystkie pre-existing w tests/test_entry_slippage.py)

PYTHONPATH=. python3 -m unittest discover -s ml/tests -q
# Ran 614 tests, errors=1 (pre-existing test_bot_capture KeyError 'pool|momentum_fast'), skipped=6

python3 -m py_compile gui/app.py ml/ml_base/copy_trading.py ml/tests/test_copy_stage6.py
# OK
```

Baseline: `tests` 62/3, `ml/tests` 582/1/6. Po Stage 6: 614 = 582 + 18 (Stage 5)
+ 14 (Stage 6), bez nowych błędów.

## 3. Bramka i ograniczenia

**Bramka PASSED.** Obserwowalność jest tylko-do-odczytu; GUI nie może uzbroić
Live, zmienić limitów ryzyka ani przekazać klucza. `EMERGENCY` nie daje się
cicho wyłączyć z panelu.

Pozostaje poza zakresem GUI: audytowany signer/key management, testnet/devnet
i ręczne uzbrojenie Live — zgodnie z `BLOCKED_PENDING_KEY_MANAGEMENT`.
Nie wykonano żadnego swapu, podpisu, transferu ani realnego zapytania sieciowego.
Nie utworzono commitów.
