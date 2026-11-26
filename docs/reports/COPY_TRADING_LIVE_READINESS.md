# Copy Trading — Live Readiness

**Data:** 2026-11-26
**Status Live: `BLOCKED_PENDING_KEY_MANAGEMENT` — kod gotowy, Live wyłączony**
(`BLOCKED`, nie `READY`; żadnej transakcji nie wykonano)
**HEAD:** `a25d64da98d782cee9c1708c9cbd130ffe0212ca` (bez commitów)

---

## 1. Co jest gotowe (contract + state machine)

`ml/ml_base/copy_live.py` implementuje pełny kontrakt bez możliwości realnego
wykonania:

```
PROPOSED → RISK_APPROVED → QUOTED → SUBMITTED → CONFIRMED → FINALIZED
                     ↓          ↓          ↓           ↓
                  BLOCKED    BLOCKED   FAILED / UNKNOWN / RECONCILIATION_REQUIRED
```

- **Idempotencja:** `intent_id = sha256(event_id + decision_id)`, unikalny
  `idempotency_key`. Restart i redelivery nie tworzą drugiego zlecenia ani
  drugiego podpisu (test `test_intent_idempotent_across_restart`).
- **Walidacja przed podpisem:** risk approval, tryb Live, status/świeżość
  quote, dokładne minta i `amount_raw`, brak pola `taker`, price impact,
  kill switch.
- **Timeout submittera:** zapis `SUBMITTED`, potem `RECONCILIATION_REQUIRED`;
  **bez automatycznego retry** (uniknięcie podwójnego swapu).
- **Failed submit:** status `FAILED`, **brak fillu** (nie fabrykujemy wyniku).
- **Confirmed:** fill z `provenance=LIVE_CONFIRMED`, zapisany w osobnych
  tabelach Live, niezależnych od PAPER.
- **Reconciliation:** porównanie rzeczywistego delta salda z oczekiwaną
  ilością; brak danych lub niedopasowanie → fail-closed.
- **Kill switch:** trwały, backendowy, z audytem (`actor`, `reason`, `ts`).
  Dostęp do `clear()` mają wyłącznie mechanizmy backendowe; GUI/ML nie mają
  ścieżki uzbrojenia Live.

Domyślny signer to `BlockedSigner` — `sign()` zawsze rzuca
`BLOCKED_PENDING_KEY_MANAGEMENT`. `MockSigner`/`MockOrderProvider`/
`MockSubmitter` są przeznaczone **wyłącznie do testów**.

`dex_bot.py` konstruuje `self._copy_live` bez signera, order providera i
submittera; `copy_tick()` go nie wywołuje. Warunek uruchomienia:
`COPY_LIVE_ENABLED=YES` **oraz** `LIVE_CONFIRM=YES` (domyślnie oba false).
GUI zwraca `controls.can_enable_live=false` i odrzuca każdą akcję `enable_live`.

Naprawiono brakujące metody produkcyjnej ścieżki LIVE: `Jupiter.buy_sol()` i
`Jupiter.sell_all()` wywołują wyłącznie istniejący `swap()` — bez nowego
podpisywania i bez nowego mechanizmu kluczy.

---

## 2. Dlaczego status to `BLOCKED`, nie `READY`

| Bloker | Stan |
|---|---|
| Zatwierdzony key management / signer | **Nie istnieje.** `BlockedSigner` blokuje każdy payload. Nie wolno go tworzyć bez zgody. |
| Testnet / devnet dry-run | Nie wykonano. |
| Wstrzyknięcie reviewed `order_provider` + `submitter` | Nie wykonano; adapter `health().live_ready=False`. |
| Jawna zgoda użytkownika na realne środki | Nie udzielona. |
| `COPY_LIVE_ENABLED=YES` i `LIVE_CONFIRM=YES` | Oba domyślnie wyłączone. |
| Osobny health-check Jupiter i reconciliation przed pierwszym swapem | Nie wykonano. |

To jest celowe: `LIVE CODE READY` oznacza kompletny, przetestowany kontrakt,
a nie pozwolenie na handel.

---

## 3. Dowody testowe (wszystkie offline)

```bash
PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage5 -q
# Ran 18 tests — OK

PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage6 -q
# Ran 14 tests — OK (GUI nie może uzbroić Live)

PYTHONPATH=. python3 -m unittest discover -s ml/tests -q
# Ran 614 tests, errors=1 (pre-existing test_bot_capture), skipped=6
```

W `test_copy_stage5.py` znajdują się m.in. testy potwierdzające: brak podpisu
przy domyślnym adapterze, brak zlecenia przy risk rejection, brak podpisu przy
stale/mismatched quote, jeden podpis przy duplikacie, wymuszenie reconciliations
po timeout, brak fillu przy failed submit, zatrzymanie nowych zleceń przy aktywnym
kill switch oraz brak prawdziwego signera/execute w źródle modułu.

---

## 4. Bezpieczna, ręczna procedura odblokowania w przyszłości
(**NIE wykonana, NIE uruchamiać teraz**)

1. Użytkownik dostarcza i zatwierdza osobny, audytowany moduł key management
   z podpisem transakcji; żaden sekret nie trafia do repo, `.env`, logów ani bazy.
2. Uruchomić pełny cykl na testnet/devnet z użyciem tego signera i osobnych
   providerów, weryfikując idempotencję, timeout i reconciliation.
3. Dopiero po zielonym teście: ustawić jednocześnie
   `COPY_LIVE_ENABLED=YES` i `LIVE_CONFIRM=YES` oraz `LIVE_MODE=live`.
4. Wstrzyknąć zatwierdzone `signer`, `order_provider`, `submitter` do
   `LiveExecutionAdapter` i potwierdzić `health().live_ready=True`.
5. Wykonać ręczny health-check Jupiter (`GET /swap/v2/order` bez `taker`),
   sprawdzić kill switch i saldo, a następnie — dopiero po wyraźnej decyzji
   użytkownika — wykonać pierwszy realny swap.

Żaden z powyższych kroków nie został wykonany podczas tej implementacji.

---

## 5. Czego NIE wolno robić

- Nie wolno dodać klucza prywatnego, seed phrase ani API key do repozytorium,
  `.env`, logów lub bazy bez wyraźnej zgody.
- Nie wolno wywoływać `/swap/v2/execute`, `sendTransaction` ani innych ścieżek
  broadcastu z nowego kodu Copy Trading.
- Nie wolno pozwolić GUI, ML ani AI advisorowi na uzbrojenie Live, zmianę
  limitów ryzyka ani wyłączenie kill switcha.
- Nie wolno automatycznie przechodzić z PAPER do LIVE.

---

## 6. Potwierdzenie

Nie wykonano żadnego prawdziwego swapu, podpisu ani transferu.
Nie utworzono commitów. HEAD pozostaje
`a25d64da98d782cee9c1708c9cbd130ffe0212ca`.

**Końcowy status modułu: `IMPLEMENTED — PAPER READY / LIVE CODE READY — LIVE DISABLED`.**
