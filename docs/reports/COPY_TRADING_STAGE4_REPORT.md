# Copy Trading — Etap 4: Paper execution i Position Manager

**Data:** 2026-11-26
**HEAD:** `a25d64da98d782cee9c1708c9cbd130ffe0212ca` (bez zmian)
**Tryb:** PAPER (domyślny). LIVE pozostaje wyłączony i nietknięty.
**Środowisko testowe:** systemowy `python3` 3.15.2, offline, izolowane bazy SQLite w `tempfile`.
**Bezpieczeństwo:** nie wykonano żadnego swapu, podpisu, transferu ani zapytania sieciowego. Nie odczytano `.env`.

## 1. Zakres

Etap 4 dodaje realistyczną, ale w pełni symulowaną warstwę wykonania Paper oraz oddzielny ledger pozycji. Nie buduje drugiego silnika, nie zmienia Risk Engine, strategii, ML, token safety ani historycznego pipeline'u.

Nowy plik: `ml/ml_base/copy_paper.py`.

Rozszerzenia:

- `ml/ml_base/copy_trading.py` — decyzja niesie ze sobą użyty quote (`decision['quote']`), żeby Paper nie robił drugiego zapytania i nie tracił provenance;
- `dex_bot.py` — wyłącznie konfiguracja Paper, inicjalizacja adapterów i wywołanie `execute_decisions()` po decyzjach w `copy_tick()`. Ogólna logika bota, LIVE i pozostałe etapy roadmapu nie zmienione.

## 2. Co zaimplementowano

### `ml/ml_base/copy_paper.py`

- **Tabele addytywne** (tworzone leniwie, bez usuwania danych):
  - `copy_paper_fills` — `fill_id`, unikalny `decision_id`, `event_id`, `signal_id`, `address`, `mint`, `side`, `qty_raw` (TEXT, raw units), `quote_id`, minta/wejścia-wyjścia, kwoty raw z quote, założenia symulacji, koszty, PnL, status, `provenance`, `created_at`;
  - `copy_paper_positions` — pozycje per `(address, mint)` z `qty_raw`, `avg_entry_sol`, zrealizowanym PnL, opłatami i statusem (`OPEN`, `PARTIALLY_CLOSED`, `CLOSED`, `EXIT_BLOCKED`);
  - `copy_paper_ledger` — zdarzenia księgi z `provenance='PAPER_SIMULATED'`.
- **`PaperExecutionAdapter.execute(decision, quote=None, context=None, now=None)`**:
  - przyjmuje wyłącznie decyzje `COPY_BUY` / `COPY_SELL` / `COPY_PARTIAL_SELL` z `risk_approved=True` i `mode='PAPER'`;
  - wymaga quote `OK`, `acceptable`, `signable=False`, `taker_sent=False`, świeżego i dokładnie pasującego do `amount_raw` oraz mintów z `sizing`;
  - brak quote, nieświeżość, mismatch, brak pozycji lub zbyt duża sprzedaż → `NO_FILL` z reason code, nigdy fałszywy fill;
  - BUY: efektywna ilość tokenów = `out_amount_raw * (1 - slippage_haircut)`, `avg_entry_sol = sol_in / eff_qty`;
  - SELL: sprzedaż z rzeczywistej pozycji Paper, ograniczona posiadaną ilością; `gross = sol_out_after - avg_entry_sol * qty_raw`, `realized = gross - fees`;
  - opłaty liczone z pól quote (`signature_fee_lamports`, `prioritization_fee_lamports`, `rent_fee_lamports`, `platform_fee` w SOL); `fee_bps` zapisywany informacyjnie, bez podwójnego liczenia;
  - jawne założenia: opóźnienie wykrycia, opóźnienie wykonania, haircut slippage, model `FULL_QUOTE_FILL`, wiek quote;
  - zapis fillu, pozycji i ledgeru w jednej transakcji `BEGIN IMMEDIATE`; replay tego samego `decision_id` jest idempotentny; błąd zapisu → rollback i `NO_FILL`;
  - moduł nie importuje Keypair/VersionedTransaction/requests, nie ma ścieżek `/execute`, `buy_sol`, `sell_all` ani `send_transaction`.
- **`PaperPositionManager`**: odczyt pozycji, fillów i ledgeru z SQLite, podsumowanie z wyraźnym `provenance='PAPER_SIMULATED'`, `mark_exit_blocked()` dla sytuacji braku ważnego exit quote (zmienia status, nie zamyka fikcyjnie pozycji).

### `dex_bot.py`

- Nowe zmienne: `COPY_PAPER_EXECUTION_ENABLED` (domyślnie `true`), `COPY_PAPER_SLIPPAGE_HAIRCUT_BPS=50`, `COPY_PAPER_DETECTION_LATENCY_SEC=2`, `COPY_PAPER_EXECUTION_LATENCY_SEC=1`.
- `Engine` tworzy `PaperExecutionAdapter` i `PaperPositionManager`, a w `copy_tick()` po zatwierdzonych decyzjach wykonuje `execute_decisions()` z tym samym kontekstem i tymi samymi quote'ami. Żadna ścieżka nie wywołuje signera ani LIVE.

## 3. Testy

Nowy plik: `ml/tests/test_copy_stage4.py` — 15 testów offline:

- BUY z aktualnym quote → fill `PAPER_SIMULATED`, pozycja i ledger;
- replay tej samej decyzji → jeden fill;
- pełna sprzedaż → netto PnL po opłatach i haircucie;
- częściowa sprzedaż → pozycja `PARTIALLY_CLOSED`;
- quote nieświeży / dla innej kwoty / decyzja niezatwierdzona / decyzja odrzucona → brak fillu;
- sprzedaż bez pozycji lub powyżej salda → brak fillu;
- restart → pozycja odczytana z SQLite i dalej zarządzana;
- brak exit quote → `EXIT_BLOCKED`, pozycja nie zamknięta;
- podsumowanie raportuje tylko Paper;
- jawne zapisanie opóźnień i haircutu;
- moduł nie zawiera kodu podpisującego ani wysyłającego transakcje.

W trakcie testów znaleziono i naprawiono dwie usterki w nowym kodzie:

1. `PaperPositionManager.positions()` nie przekazywał parametrów do zapytania z `WHERE` (`sqlite3.ProgrammingError`);
2. jednostki `avg_entry_sol` i PnL sprzedaży były błędnie dzielone przez `LAMPORTS_PER_SOL`, mimo że pozycja przechowuje qty w raw units. Poprawiono na konsekwentne SOL na raw unit.

### Komendy i wyniki

```
$ python3 -m py_compile ml/ml_base/copy_paper.py ml/ml_base/copy_trading.py \
    ml/ml_base/wallet.py ml/ml_base/jupiter_quote.py dex_bot.py \
    ml/tests/test_copy_stage4.py
(brak błędów)

$ PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage4 -q
Ran 15 tests in 0.109s — OK

$ PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage1 \
    ml.tests.test_copy_stage2 ml.tests.test_copy_stage3 \
    ml.tests.test_copy_stage4 ml.tests.test_copy_trading ml.tests.test_wallet -q
Ran 138 tests in 3.152s — OK

$ PYTHONPATH=. python3 -m unittest discover -s tests -q
Ran 62 tests in 0.169s — FAILED (failures=3)
  test_entry_slippage: 3 failures — identyczne jak baseline sprzed zmian

$ PYTHONPATH=. python3 -m unittest discover -s ml/tests -q
Ran 582 tests in 8.961s — FAILED (errors=1, skipped=6)
  test_bot_capture::test_accepted_paper_entry_records_and_persists_its_decision_id
  KeyError: 'pool|momentum_fast' — identyczne jak baseline sprzed zmian

$ git diff --check
(brak błędów)
```

Porównanie z baseline: `tests` 62/3 bez zmian; `ml/tests` 515 → 582 testy (brak nowych error/failure). Nowe testy: 15.

## 4. Bramka etapu

**PASSED.**

- Paper wykonuje wyłącznie decyzje zatwierdzone przez istniejący Risk Engine.
- Fill opiera się na zweryfikowanym quote dla dokładnej kwoty i pary mintów.
- Paper nie wykonuje transakcji, nie podpisuje, nie zmienia prawdziwego salda i nie wywołuje kodu LIVE.
- Ledger Paper jest odseparowany i oznaczony `PAPER_SIMULATED`.
- PnL netto, koszty i założenia są odtwarzalne z bazy.
- Restart i replay są idempotentne.
- Nie ma nowych regresji względem zbaseline'owanych 4 znanych błędów.

## 5. Ograniczenia i dalsze etapy

- Stage 4 nie wprowadza jeszcze adaptera LIVE; `LIVE_ENABLED` pozostaje nieaktywne.
- Brak quote wyjściowego oznacza `EXIT_BLOCKED` i alert w ledgerze — nie jest to traktowane jako zamknięcie pozycji.
- Paper nie modeluje częściowych fillów dostawcy; przyjmuje konserwatywny pełny fill z jawnym haircutem slippage.
- Kolejny etap: Stage 5 — kontrakt i state machine LIVE wyłącznie na mockach, z `BLOCKED_PENDING_KEY_MANAGEMENT` i bez żadnej realnej transakcji.
