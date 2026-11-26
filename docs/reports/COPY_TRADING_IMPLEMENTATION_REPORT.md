# Copy Trading — Implementation Report

**Status końcowy: `IMPLEMENTED — PAPER READY / LIVE CODE READY — LIVE DISABLED`**

**Data:** 2026-11-26
**HEAD przed:** `a25d64da98d782cee9c1708c9cbd130ffe0212ca`
**HEAD po:** `a25d64da98d782cee9c1708c9cbd130ffe0212ca` (bez zmian)
**Repo przed:** `## main...origin/main`; dwa pre-existing nieśledzone dokumenty użytkownika
(`docs/CryptoBot_ETAP4_2_1_FINAL_SEMANTIC_AUDIT.md`,
`docs/reports/HISTORICAL_DATA_STAGE4_2_EXTENDED_AUDIT_REPORT.md`) — nie ruszone.
**Repo po:** `## main...origin/main`; 5 zmodyfikowanych plików śledzonych + nowe pliki
modułów, testów i raportów. **Żadnych commitów.**

---

## 1. Co faktycznie zaimplementowano

Istniejący moduł Copy Trading został **rozszerzony, nie zdublowany**. Nie powstał
drugi silnik, drugi risk manager, druga baza ani drugi GUI.

| Etap | Co dodano | Bramka |
|---|---|---|
| 0 | Audit baseline, mapa przepływu, znane błędy | PASSED |
| 1 | Kanoniczne zdarzenia, finality/data quality, snapshot digest, atomowy batch, checkpoint, dedup | PASSED |
| 2 | `jupiter_quote.py` — wyłącznie quote-only (`GET /swap/v2/order`, bez `taker`) | PASSED |
| 3 | `CopyDecisionEngine` + sizing; jedyną autorytetem ryzyka pozostał `Engine.authorize_copy_trade()` | PASSED |
| 4 | `copy_paper.py` — realistyczny ledger PAPER, pozycje, PnL netto | PASSED |
| 5 | `copy_live.py` — kompletny kontrakt Live + mocki, `BlockedSigner`, kill switch | PASSED |
| 6 | GUI/API — obserwowalność tylko-do-odczytu i audytowalne kontrolki | PASSED |
| 7 | Pełna regresja i raporty końcowe | PASSED |

Naprawiono również istniejący, krytyczny błąd produkcyjnej ścieżki LIVE:
`dex_bot.py` wywoływał `ex.buy_sol()` / `ex.sell_all()`, których `jupiter_exec.py`
nie definiował. Dodano cienkie wrappery wywołujące wyłącznie istniejący `swap()`.
Poprawiono interpretację `priceImpact` (V2 = punkty procentowe; przestarzały
`priceImpactPct` = ratio) i etykietę `impact_pct`.

---

## 2. Lista zmienionych i nowych plików

**Zmodyfikowane (śledzone):**

- `dex_bot.py` — konfiguracja, persistent tracker, atomowy batch, decyzje,
  PAPER execution, adapter Live (wyłącznie skonstruowany, nigdy nie wywołany).
- `gui/app.py` — `GET /api/copy_trading`, `POST /api/copy_controls`, widok statusu.
- `jupiter_exec.py` — brakujące wrappery LIVE, poprawka price impact.
- `ml/ml_base/copy_trading.py` — core, zdarzenia, decyzje, kontrolki, metryki.
- `ml/ml_base/wallet.py` — jakość danych, finality, digest, atomowy snapshot.

**Nowe moduły:**

- `ml/ml_base/jupiter_quote.py`
- `ml/ml_base/copy_paper.py`
- `ml/ml_base/copy_live.py`

**Nowe testy (99 testów offline):**

- `ml/tests/test_copy_stage1.py` (19), `test_copy_stage2.py` (16),
  `test_copy_stage3.py` (17), `test_copy_stage4.py` (15),
  `test_copy_stage5.py` (18), `test_copy_stage6.py` (14).

**Nowe raporty:** `COPY_TRADING_BASELINE_AUDIT.md`, `COPY_TRADING_STAGE1_REPORT.md`
… `COPY_TRADING_STAGE6_REPORT.md` oraz trzy raporty końcowe.

---

## 3. Architektura po zmianach (rzeczywisty przepływ)

```
 RPC / GMGN (publiczne, bez kluczy)
        │
        ▼
 WalletTracker.fetch_wallet_intel()          [wallet.py]
 quality=OK|DEGRADED|UNAVAILABLE, finality, snapshot_digest
        │
        ▼
 CopyTrader.check_wallet_atomic()            [copy_trading.py]
        │  detect_copy_signals() → CopySignal(event_id, reason_codes)
        │  record_copy_batch(): sygnały + copy_events + snapshot
        │                      + checkpoint + audyt — JEDNA transakcja
        ▼
 CopyDecisionEngine.decide_signals()         [copy_trading.py]
        │  plan_copy_size() → JupiterQuoteAdapter.quote()
        │                     GET /swap/v2/order, BEZ taker, BEZ klucza
        │  CopyDecisionEngine.decide() → walidacja quote, age, mint, amount
        ▼
 Engine.authorize_copy_trade()               [dex_bot.py]
 JEDYNY autorytet ryzyka: halts, hard limits, exposure, open positions,
 rezerwa SOL, duplikat pozycji, impact, wiek quote
        │
        ▼
 PaperExecutionAdapter.execute_decisions()   [copy_paper.py]
 copy_paper_fills / copy_paper_positions / copy_paper_ledger
 provenance = PAPER_SIMULATED
        │
        ▼
 GUI: GET /api/copy_trading, POST /api/copy_controls   [gui/app.py]
 backend egzekwuje uprawnienia; GUI nie ma enable-live

 LiveExecutionAdapter                        [copy_live.py]
 SKONSTRUOWANY, ale WYŁĄCZONY. copy_tick() go nie wywołuje.
 BlockedSigner = BLOCKED_PENDING_KEY_MANAGEMENT.
```

ML (`RESEARCH_ONLY`, `can_place_trade=False`) i AI advisor pozostają advisory.
Nie zmieniono `predict.py`, `evaluation.py`, `fees.py`, `token_risk.py`, `kol.py`.

---

## 4. Migracje (addytywne, bez destrukcji)

Wszystkie nowe tabele tworzone są przez `CREATE TABLE IF NOT EXISTS`, a nowe
kolumny przez `ALTER TABLE ... ADD COLUMN` w `try/except` (idempotentnie).
**Nie usunięto ani nie zresetowano żadnej bazy, CSV ani pliku stanu.**
Nie utworzono UNIQUE na legacy `copy_signals.dedup_key` (92762 starych wierszy);
uniq jest tylko na nowej kolumnie `event_id` (indeks częściowy).

- `wallet.py`: `wallet_snapshots` += `data_quality`, `finality_status`,
  `snapshot_digest`, `provider_ok`, `latest_signature`, `latest_slot`.
- `copy_trading.py`: nowe `copy_events`, `copy_module_state`,
  `copy_audit_events`, `copy_decisions`; `copy_signals` += 11 kolumn
  (event_id, event_type, finality, reason codes itd.).
- `jupiter_quote.py`: `copy_quote_snapshots`.
- `copy_paper.py`: `copy_paper_fills`, `copy_paper_positions`, `copy_paper_ledger`.
- `copy_live.py`: `copy_live_intents`, `copy_live_orders`,
  `copy_live_execution_attempts`, `copy_live_reconciliations`,
  `copy_live_fills`, `copy_live_module_state`.

---

## 5. Przykłady (SYNTETYCZNE DANE TESTOWE — nie są prawdziwymi transakcjami)

**Zdarzenie wejściowe (mock):**

```json
{"event_id":"event-1","address":"wallet-1","token":"Token111…",
 "event_type":"BUY","data_quality":"OK","finality_status":"confirmed",
 "observed_at":1700000000,"source_balance_before":0,"source_balance_after":10}
```

**Decyzja (mock, po autoryzacji ryzyka):**

```json
{"decision":"COPY_BUY","risk_approved":true,"mode":"PAPER",
 "sizing_policy":"FIXED_AMOUNT","amount_raw":"50000000","reason_codes":[]}
```

**Quote (MOCK — z testów Stage 2/5, `signable=false`, `taker_sent=false`):**

```json
{"status":"OK","acceptable":true,"input_mint":"So111…112",
 "output_mint":"Token111…","amount_raw":"50000000",
 "out_amount_raw":"1000000","price_impact_pct":0.4,
 "quote_age_ms":1000,"quote_id":"quote-1"}
```

**Symulowany fill (MOCK — PAPER_SIMULATED, haircut 50 bps):**

```json
{"side":"BUY","qty_raw":"995000","cost_sol":0.05,
 "avg_entry_sol":5.025e-8,"provenance":"PAPER_SIMULATED",
 "assumptions":{"fill_model":"FULL_QUOTE_FILL","slippage_haircut_bps":50,
                "detection_latency_sec":2,"execution_latency_sec":1}}
```

---

## 6. Potwierdzenie bezpieczeństwa

- Nie wykonano **żadnego** swapu, podpisu, transferu ani realnego zapytania
  handlowego. Wszystkie testy są offline; handlery HTTP w testach GUI działają
  na double w pamięci.
- Nie dodano klucza API, płatnego planu, sekretu w `.env`, repo, logach ani bazie.
- Nie odczytano `.env` podczas implementacji.
- Nie utworzono commitów; HEAD bez zmian.
- `RESEARCH_ONLY` / `can_place_trade=False` nienaruszone.
- Limit rate Jupitera: 0.5 RPS / 30 żądań na 60 s (bez klucza), przestrzegany
  przez quote adapter; `/execute` nie jest wywoływany nigdzie w nowym kodzie.

---

## 7. Jak uruchomić PAPER (bezpieczna ścieżka)

```bash
cd <repo>
# systemowy python3 (repo venv jest uszkodzony)
export LIVE_MODE=off
export COPY_DECISION_ENABLED=true
export COPY_PAPER_EXECUTION_ENABLED=true
export COPY_SIZING_POLICY=FIXED_AMOUNT
export COPY_FIXED_SOL=0.05
export COPY_MAX_QUOTE_AGE_SEC=10
export COPY_MAX_PRICE_IMPACT_PCT=10
PYTHONPATH=. python3 dex_bot.py
```

Panel: `PYTHONPATH=. python3 gui/app.py` → `http://127.0.0.1:8765`.
Wszystkie zapisy execution mają `provenance=PAPER_SIMULATED`.

## 8. Jak Bezpiecznie Odblokować Live w przyszłości (NIE teraz)

Wymagane, zanim cokolwiek zostanie uzbrojone:

1. Zatwierdzony mechanizm key management / signer (obecnie nie istnieje;
   `BlockedSigner` zwraca `BLOCKED_PENDING_KEY_MANAGEMENT`).
2. Testnet/devnet i pełna procedura reconciliation dla niepewnych submitów.
3. Jawna zgoda użytkownika oraz jednoczesne `COPY_LIVE_ENABLED=YES`
   **i** `LIVE_CONFIRM=YES` (domyślnie oba są wyłączone).
4. Wstrzyknięcie zatwierdzonych `order_provider` i `submitter` do
   `LiveExecutionAdapter` — bez tego `health().live_ready=False`.
5. Osobny health-check Jupiter i kill switch przed pierwszym swapem.

Nie wykonano żadnego z powyższych kroków. Szczegóły w
`docs/reports/COPY_TRADING_LIVE_READINESS.md`.

---

## 9. Pozostałe ograniczenia

- `SOURCE_RATIO` i `PORTFOLIO_PERCENT` wymagają kontekstu (`sol_usd`,
  `copy_capital_sol`); domyślnie używany jest `FIXED_AMOUNT`.
- Brak quote na wyjściu → pozycja dostaje `EXIT_BLOCKED`, nie jest zamykana
  fikcyjnym wypełnieniem.
- Metryki iOS/quote-error rate nie są symulowane — zwracają `None`, dopóki
  nie zostaną rzeczywiście zmierzone.
- Publiczne źródła (RPC/GMGN) bez kluczy podlegają własnym limitom; adapter
  Jupitera nie omija ograniczeń 0.5 RPS / 30 na 60 s.
