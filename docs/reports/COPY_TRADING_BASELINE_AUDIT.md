# CryptoBot — Copy Trading Baseline Audit (Etap 0)

**Data:** 2026-11-26\
**Specyfikacja źródłowa:** `<workdir>/COPY_TRADING_FULL_MODULE_PAPER_LIVE_OPENCODE.md`\
**Repozytorium:** `<repo>`\
**Zakres:** audyt istniejącego kodu i baseline testów. **Brak zmian runtime.**

---

## 1. Stan wyjściowy

```text
git status --short --branch
## main...origin/main
?? docs/CryptoBot_ETAP4_2_1_FINAL_SEMANTIC_AUDIT.md
?? docs/reports/HISTORICAL_DATA_STAGE4_2_EXTENDED_AUDIT_REPORT.md

git rev-parse HEAD
a25d64da98d782cee9c1708c9cbd130ffe0212ca

git log -1 --oneline
a25d64d fix(historical): complete ETAP 4.2.1 final semantic audit
```

Dwa pliki nieśledzone to istniejąca praca użytkownika — **nie zostały dotknięte**.
HEAD ze specyfikacji (`8720646f…`) nie jest aktualny; audyt oparto na `a25d64d`.

Zawartość `.env` ani plików `.env.bak.*` nie była czytana ani raportowana.
`git diff --check` przed zmianami: brak danych (czysty indeks dla plików śledzonych).

---

## 2. Baseline testów

### 2.1 Środowisko

| Element | Wartość |
|---|---|
| interpreter użyty do baseline | systemowy `python3` 3.15.2 (`/usr/bin/python3`) |
| `requests` | 2.34.2 (systemowy) |
| `venv/` repo | **uszkodzony**: brak `pip` i brak `requests` → `ModuleNotFoundError: requests` we wszystkich 7 modułach testowych runtime i w 4 modułach ML |
| ML | zainstalowane (`pandas`, `numexpr`); 6 testów skip |
| izolacja | testy uruchomione bez kopiowania aktywnej bazy; żadne pliki śledzone nie zmieniły się po teście |

Uruchomienie przez `venv/bin/python` daje 7 błędów importu w `tests/` i 4 w
`ml/tests/` — to **problem środowiska, nie regresja kodu**. Dalszy baseline
oparto na systemowym interpreterze, który ma wymagane zależności.

### 2.2 Wyniki (przed zmianami)

| Komenda | Wynik | Czas | Status |
|---|---|---|---|
| `PYTHONPATH=. python3 -m unittest discover -s tests` | Ran 62 — failures=3 | 0.63 s real | pre-existing failures |
| `PYTHONPATH=. python3 -m unittest discover -s ml/tests` | Ran 515 — errors=1, skipped=6 | 7.26 s real | pre-existing error |

Szczegóły znanych błędów:

- `tests/test_entry_slippage.py`: 3 failures —
  `test_blocks_entry_when_modeled_slippage_exceeds_limit`,
  `test_allows_entry_at_or_below_slippage_limit`,
  `test_pool_live_exposure_cap_blocks_live_order`
  (`engine.pos == {}` / brak oczekiwanych ramion). Zgodne z
  `docs/reports/HISTORICAL_DATA_STAGE4_2_REPAIR_REPORT.md:207-215` — „trzy
  niezwiązane błędy … i konfiguracja ARMs”.
- `ml/tests/test_bot_capture.py::test_accepted_paper_entry_records_and_persists_its_decision_id`
  — `KeyError: 'pool|momentum_fast'`; udokumentowane w
  `docs/reports/HISTORICAL_DATA_STAGE4_2_REPAIR_REPORT.md:195-205`.
- 6 skipów w ML to istniejące, celowe pominięcia.

**Bramka porównawcza:** po implementacji wynik musi być co najmniej taki sam
(62/515 z tymi samymi 4 znanymi błędami); nowe błędy = regresja.

---

## 3. Rzeczywisty przepływ Copy Trading (stan obecny)

### 3.1 Diagram wywołań (wszystkie ścieżki potwierdzone w kodzie)

```text
dex_bot.main()                                        dex_bot.py:2131
  └─ pętla główna                                      dex_bot.py:2154
      └─ co COPY_TICK_SEC (domyślnie 60): eng.copy_tick()   dex_bot.py:2166-2168
          ├─ CopyWatchlist.addresses(enabled_only=True)      copy_trading.py:257
          │    └─ SQLite copy_watchlist                      copy_trading.py:115-122
          ├─ WalletTracker() (NOWY obiekt co tick)           wallet.py:941; dex_bot.py:1991
          │   └─ fetch(addr) → fetch_wallet_intel()          wallet.py:950, :580
          │       ├─ GMGNWalletSource                        wallet.py:212 (brak metod wallet_* w gmgn.py → pusty)
          │       └─ RPCWalletSource                        wallet.py:295
          │           ├─ getBalance                         wallet.py:299
          │           ├─ getTokenAccountsByOwner (2 programy) wallet.py:309-316
          │           └─ getSignaturesForAddress limit=1000  wallet.py:347-348
          ├─ latest_wallet_snapshot(addr) → wallet_snapshots wallet.py:776; dex_bot.py:2028-2054
          ├─ CopyTrader.check_wallet(current, previous)      copy_trading.py:618
          │   ├─ detect_copy_signals()                      copy_trading.py:266
          │   ├─ record_copy_signal() → copy_signals         copy_trading.py:418
          │   └─ mark_copied(..., "paper_advisory")          copy_trading.py:530, :648-653
          └─ WalletTracker.record(current) → wallet_snapshots wallet.py:959; dex_bot.py:2063-2067

GUI (tylko odczyt + zapis watchlisty):
  GET  /api/state  → snapshot() → _watchlist_payload(), _copy_trading_payload()   gui/app.py:464, :756, :767
  GET  /api/wallets, /api/wallets/<addr>                                    gui/app.py:634, :695
  POST /api/watchlist → _manage_watchlist() → CopyWatchlist.add/remove()    gui/app.py:1260-1296, :1696
```

### 3.2 Mapa kroków z pkt 2.2 specyfikacji

| # | Krok | Realna lokalizacja | Uwaga |
|---|---|---|---|
| 1 | Konfiguracja walletów | `copy_watchlist` (SQLite), `CopyWatchlist.add()` `copy_trading.py:196`; GUI `gui/app.py:1260-1296` | brak env-listy; `set_enabled()` bez callera produkcyjnego |
| 2 | Pobieranie aktywności on-chain | `RPCWalletSource.fetch_wallet_intel()` `wallet.py:295-382`; `SOLANA_RPC` `wallet.py:289` | publiczny RPC, 3 metody JSON-RPC |
| 3 | Wykrywanie transakcji | **brak** — `detect_copy_signals()` `copy_trading.py:266` porównuje zestawy mintów, nie transakcje | nie ma parsera instrukcji ani signature-level flow |
| 4 | Szczegóły i finalizacja tx | **brak** — `getSignaturesForAddress` bez `commitment`/`confirmationStatus`/`err` `wallet.py:347` | fail-closed nie jest zaimplementowany na tym poziomie |
| 5 | Zmiany sald | `uiAmountString` z `getTokenAccountsByOwner` `wallet.py:337-343` | tylko jako listy mintów w detectorze |
| 6 | Normalizacja BUY/SELL | `copy_trading.py:350-380` | obecność/zniknięcie mintu; `amount_usd=None`, `confidence="low"` |
| 7 | Deduplikacja/checkpoint | `record_copy_signal()` `copy_trading.py:432-449`; snapshot w `wallet_snapshots` | brak checkpointu; dedup nie atomiczny |
| 8 | Wycena/quote | `jupiter_exec.Jupiter.quote()` `jupiter_exec.py:204` → `GET /swap/v2/order` bez `taker` | **niepodłączone do copy flow** |
| 9 | Decyzja kopiowania | `CopyTrader._should_copy()` `copy_trading.py:656` | wyłącznie próg `confidence` |
| 10 | Sizing + Risk Engine | **brak** — `max_position_usd` i `slippage_bps` są nieużywane (`copy_trading.py:613-614`) | brak wywołania centralnego risk managera |
| 11 | PAPER execution | **brak** — `mark_copied(..., "paper_advisory")` `copy_trading.py:650` | tylko flaga w bazie, bez fillu |
| 12 | LIVE execution | **brak ścieżki z copy**; istniejący LIVE w `dex_bot._live_buy/_live_sell` `dex_bot.py:1640,1684` | zepsuty kontrakt — patrz §5.1 |
| 13 | Pozycje i wyjścia | `Engine.pos`/`_manage*` `dex_bot.py:1318,1840` | dotyczy strategii, nie copy |
| 14 | PnL/koszty/audyt | `dex_trades.csv`, `dex_live_trades.csv`, `dex_execution.jsonl` `dex_bot.py:922-939`, `execution_quality.py:16` | copy nie zapisuje PnL |
| 15 | Restart/recovery | `Engine._load()` `dex_bot.py:842` + `latest_wallet_snapshot()` | brak atomowości — patrz B8 |
| 16 | GUI/API | `gui/app.py:756-793`, `:931`, `:1621-1637` | panel advisory, bez przycisku live copy (`gui/app.py:2194`) |

**Wniosek bramkowy:** istnieje **jeden** moduł copy (`ml/ml_base/copy_trading.py` +
`ml/ml_base/wallet.py`) i jest adapterem snapshotów, bez silnika
wykonania. Nie wolno budować drugiego copy engine — rozszerzyć ten istniejący.

---

## 4. Właściciele stanu, ryzyka i wykonania (do ponownego użycia)

| Odpowiedzialność | Właściciel | Kontrakt |
|---|---|---|
| Watchlista walletów | `CopyWatchlist` `copy_trading.py:187-258` | `add/remove/set_enabled/get_entries/addresses` |
| Snapshoty portfela | `record_wallet_snapshot`, `latest_wallet_snapshot` `wallet.py:694,776` | SQLite `wallet_snapshots` |
| Dane on-chain | `RPCWalletSource` `wallet.py:278` + `_RpcCaller` `wallet.py:94` | `fetch_wallet_intel(address)` |
| Sygnały copy | `detect_copy_signals`, `record_copy_signal`, `copy_summary` `copy_trading.py:266,418,546` | SQLite `copy_signals` |
| Wspólna pamięć / audyt | `ml/ml_base/db.py`, `store.py` `db.py:29-43,388` | SQLite lub PostgreSQL przez `DATABASE_URL` |
| Wykonanie PAPER (strategii) | `Engine._entries/_manage/_close_position` `dex_bot.py:1318,1840,1524` | `dex_trades.csv` |
| Wykonanie LIVE (strategii) | `jupiter_exec.Jupiter` `jupiter_exec.py:111-440` | `quote/check_entry/swap`, klucz tylko w `self.kp` |
| Ryzyko / kill switch | `Engine._risk_mult`, `_live_risk_ok`, `_enforce_limits`, `_current_hard_limit_reasons` `dex_bot.py:1190,1600,1923,1907` | `dex_state.json` (atomiczny zapis `:908-914`) |
| Autoryzacja egzekucji | `Engine` + `main()` (`LIVE_MODE`, `LIVE_CONFIRM`, limity) `dex_bot.py:132-153,2131-2146` | GUI/ML nie mają dostępu do signera |
| ML / predykcje | `ml/ml_base/predict.py:144-161`, `evaluation.py:995-999`, `shadow.py:48` | `RESEARCH_ONLY`, `can_place_trade=False` |
| Doradca AI | `ai_advisor.allow()` `ai_advisor.py:195-214` | tylko veto; brak prawa do zlecenia |
| Telemetria | `execution_quality.record()` `execution_quality.py:16-28` | append-only, nie gatinguje |
| GUI | `gui/app.py` | odczyt stanu + start/stop + watchlista; `X-GUI: 1` |

**Niewykorzystane, ale istniejące elementy:** `wallet_baselines`
(`wallet.py:668-684,832-921`) — tabele i helpery bez writera produkcyjnego;
`kol.py` — wyłącznie testy; `wallet_for_decision()` — bez callera.

---

## 5. Potwierdzone luki i błędy (wszystkie na kodzie sprzed zmian)

### 5.1 Krytyczne: zepsuty kontrakt LIVE (niezależny od copy)

`Engine._live_buy()` wywołuje `ex.buy_sol(...)` (`dex_bot.py:1652`),
`Engine._live_sell()` wywołuje `ex.sell_all(...)` (`dex_bot.py:1704`),
`live_check.check_trade()` jw. (`live_check.py:205-207`).
`jupiter_exec.Jupiter` definiuje tylko `quote/order/check_entry/swap/…`
(`jupiter_exec.py:111-440`) — **nie ma `buy_sol` ani `sell_all`**. Jedyna
definicja `buy_sol` w repozytorium to atrapa w `tests/test_token_safety.py:83`.
Wynik: realne wejście/wyjście podniosłoby `AttributeError` przed podpisaniem.
Testy nie wykrywają tego, bo mockują duck-typed executor. Naprawa tego
kontraktu jest warunkiem dopuszczenia LIVE (Etap 5), ale **nie może być
wykonana przez podpisanie prawdziwej transakcji**.

### 5.2 Copy flow

| ID | Błąd | Dowód |
|---|---|---|
| B1 | **Pierwszy snapshot nie generuje fałszywych BUY** — poprawka już jest | `copy_trading.py:312-314`, test `ml/tests/test_copy_trading.py:131` |
| B2 | Awaria providera daje pusty snapshot, który staje się baseline → następny dobry odczyt generuje fałszywe BUY | `wallet.py:363-382` (holdings=[] przy błędzie), `:594-601` (zawsze `WalletIntel`), `dex_bot.py:2063-2067`, `copy_trading.py:342-380`; test `ml/tests/test_wallet.py:228-238` utrwala zachowanie |
| B3 | Zły/ niekompletny JSON baseline jest nadpisywany jako „świeży” | `dex_bot.py:2037-2053` |
| B4 | Częściowa sprzedaż (10→4) niewidoczna — porównanie zbiorów mintów | `copy_trading.py:347-348,366-380` |
| B5 | Dedup key bez signature/slot/czasu: `address\|token\|action\|token_amount` | `copy_trading.py:432-436` |
| B6 | Dedup SELECT→INSERT nieatomowy, brak `UNIQUE(dedup_key)` | `copy_trading.py:441-449`, indeks `:176` |
| B7 | `mark_copied` oznacza `sig["signal_id"]` zamiast id zwróconego przez `record_copy_signal` → 0 zaktualizowanych wierszy | `copy_trading.py:645,650`; `mark_copied():536-541` |
| B8 | Zapis sygnału i snapshotu w dwóch transakcjach → crash daje replay | `dex_bot.py:2058-2067` |
| B9 | Transfer/airdrop mylony z BUY/SELL; failed tx liczona jako aktywność | `copy_trading.py:350-380`; `wallet.py:347-359` (brak `err`/`confirmationStatus`) |
| B10 | `tx_count_24h` nie zawsze 24 h; brak paginacji (`limit=1000`) | `wallet.py:347-361` |
| B11 | Stale baseline: brak zapisu do `wallet_baselines` → GUI nigdy nie pokazuje stale | `wallet.py:832-866`, `gui/app.py:654-676` |
| B12 | Cache/breaker/rate-limiter `WalletTracker` tracone co tick; nieużywany drugi `_RpcCaller` | `dex_bot.py:1991`, `wallet.py:946` |
| B13 | `COPY_AUTO_COPY` — komentarz mówi `=1`, kod wymaga dokładnie `YES` | `dex_bot.py:207-208` |
| B14 | Sizing (`max_position_usd`, `slippage_bps`) martwe; brak `amount_usd` w sygnałach | `copy_trading.py:361,613-614` |
| B15 | >50 walletów: pełny cykl >300 s → większość walletów traci okno detekcji (bezpieczne, ale lossy) | `dex_bot.py:2009-2016`, `copy_trading.py:331-338` |
| B16 | GUI pokazuje `copied=1` dla `paper_advisory` bez fillu | `copy_trading.py:648-653`, `gui/app.py:2637-2638` |
| B17 | `copy_trading.kol_consensus` i `kol.kol_consensus` to różne funkcje o tej samej nazwie | `copy_trading.py:737`, `kol.py:201` |
| B18 | `gui/app.py:937`: `db_path=DEFAULT_DB if False else None` — martwy warunek | `gui/app.py:937` |

### 5.3 Jupiter — aktualny kontrakt (zweryfikowany 2026-11-26)

Źródła: `https://developers.jup.ag/docs/swap/overview`,
`…/docs/swap/order-and-execute.md`, `…/docs/api-reference/swap/order.md`,
`…/docs/api-reference/swap/execute.md`, `…/docs/portal/rate-limits.md`,
`…/docs/price/index.md`, `…/docs/llms-full.txt`.

- **Korekta specyfikacji:** oficjalny V2 **nie ma** `GET /swap/v2/quote`.
  Quote-only to `GET /swap/v2/order` **bez `taker`**. `/quote` to legacy V1
  (`https://api.jup.ag/swap/v1/quote`, „no longer actively maintained”).
- Keyless: **0.5 RPS**, 60-second sliding window, per organisation.
  `/swap/v2/execute` ma osobny bucket (Keyless 20 RPS).
- `priceImpact` to punkty procentowe; `priceImpactPct` jest deprecated.
- `fees` nie jest polem V2 — są `feeBps`, `platformFee`, `signatureFeeLamports`,
  `prioritizationFeeLamports`, `rentFeeLamports`.
- Price V3: dokumenty są sprzeczne (guide mówi „all requests require key”,
  overview/FAQ i live probe 200 bez klucza przy 0.5 RPS). **Nie dodawać klucza.**
- `jupiter_exec.py` jest w dużej mierze zgodny z V2 (`order()` `:179-202`,
  `quote()` bez taker `:204-209`, `swap()` → `/execute` `:326-397`), ale:
  - `jupiter_exec.py:201` preferuje deprecated `priceImpactPct` bez konwersji;
    `check_entry():229,238` mnoży przez 100 → przy usunięciu pola 100× błąd;
  - ścieżka Jito `:347-370` wysyła transakcję z `/order` poza `/execute`
    (dokumentacja zaleca `/build` dla własnego landingowania);
  - `quote()` zwraca `impact_pct` będący w istocie ułamkiem, a
    `dex_bot.py:1778` zapisuje go jako `price_impact_pct`;
  - `swap()` nie ma `buy_sol`/`sell_all` (patrz §5.1).

---

## 6. Plan plików do zmiany (do zatwierdzenia na bramce Etapu 0)

| Etap | Pliki | Charakter zmiany |
|---|---|---|
| 1 | `ml/ml_base/copy_trading.py`, `ml/ml_base/wallet.py`, `dex_bot.py` (tylko `copy_tick`), `ml/ml_base/db.py` (addytywne tabele), nowe testy w `ml/tests/` | snapshoty, dedup, finality, normalizacja, recovery — bez zmian w `_entries/_manage` |
| 2 | nowy `jupiter_quote.py` (adapter quote-only) + testy; **bez dotykania `jupiter_exec.swap()`** | cache, rate limiter, reason codes, świeżość |
| 3 | rozszerzenie `copy_trading.py` o decision/sizing + wywołanie **istniejącego** `Engine` risk gate; testy | bez nowego risk engine |
| 4 | nowy `copy_paper.py` (ledger Paper) + integracja z `copy_trading.py`; testy | osobny ledger, brak signera |
| 5 | nowy `copy_live.py` (kontrakt + mock + `BLOCKED_PENDING_KEY_MANAGEMENT`) + testy | signer pozostaje `jupiter_exec.Jupiter`, niedostępny z GUI/ML; naprawa `buy_sol`/`sell_all` **bez realnego wykonania** |
| 6 | `gui/app.py` (rozszerzenie istniejących endpointów) + testy | backend egzekwuje uprawnienia |
| 7 | `docs/reports/COPY_TRADING_*.md` (4 raporty) | dokumentacja rzeczywistego stanu |

**Nie zmieniamy:** `dex_bot.py` poza `copy_tick()` i startupowym wstrzyknięciem
zależności; `jupiter_exec.py` poza kontraktem wywołań opisanym w §5.1/5.3;
`ai_advisor.py`, `ml/ml_base/predict.py`, `ml/ml_base/adaptive_strategy.py`,
`memory.py`, historycznego pipeline'u `ml/ml_base/historical/`, strategii
`ARMS`, konfiguracji `RESEARCH_ONLY`/`can_place_trade=False`.

---

## 7. Ryzyka migracji i kompatybilności

1. **Baza współdzielona:** `db.py:29-43` wybiera SQLite albo PostgreSQL w
   zależności od `DATABASE_URL`; nowe tabele muszą działać na obu backendach
   (addytywne `CREATE TABLE IF NOT EXISTS`, `ALTER TABLE … ADD COLUMN` tylko
   gdy kolumna nie istnieje).
2. **Istniejące dane:** `copy_signals` ma już wiersze z dedup key starego
   formatu. Zmiana klucza musi być kompatybilna wstecz (nowa kolumna/nowa
   wersja zamiast modyfikacji starej). Nie kasować starych wierszy.
3. **Snapshots:** `wallet_snapshots` zawiera historyczne rekordy z
   `holdings_json` różnej jakości. Nowy detector musi oznaczać `data_quality`
   i nie traktować starych wpisów jako świeżego baseline.
4. **Brak atomowości** (B8): każda nowa tabela/checkpoint musi mieć jawny
   porządek zapisu i test crasha pomiędzy zapisem eventu a checkpointem.
5. **Rate limits:** keyless 0.5 RPS — nowy adapter quote musi współdzielić
   limiter z istniejącym `jupiter_exec` albo mieć osobny, udokumentowany
   budżet; bez rotacji IP/kluczy.
6. **Wsteczna zgodność testów:** 4 znane błędy baseline muszą pozostać
   jedynymi błędami po Etapie 1–7.

---

## 8. Czego NIE przebudowywać

- Istniejącego `Engine`, strategii, `memory.py`, `Risk Engine` (`_enforce_limits`
  i sp.), `Portfolio Allocator`, ML/shadow learning, token safety
  (`_hard_verdict`, RugCheck, GMGN), podziału PAPER/LIVE CSV.
- `RESEARCH_ONLY` i `can_place_trade=False` w Predictive Intelligence.
- Domyślnego `LIVE_MODE=off` / `COPY_AUTO_COPY=False`.
- `jupiter_exec.py` jako jedynego miejsca trzymającego keypair i podpisującego.
- GUI jako warstwy tylko do odczytu/start-stop z `X-GUI: 1`.
- Plików stanu i baz danych użytkownika (bez resetów, bez usuwania).

---

## 9. Bramka Etapu 0

**Status: AUDYT ZAKOŃCZONY — CZEKAM NA AKCEPTACJĘ PLANU PLIKÓW I RYZYK.**

Wiadomo, gdzie przebiega obecny flow (§3), kto jest właścicielem stanu,
ryzyka i wykonania (§4), które błędy są potwierdzone (§5) i jakie zmiany są
planowane (§6). Nie rozpoczęto implementacji. Nie wykonano żadnego swapu,
podpisu ani transferu. Live pozostaje wyłączony.

Dopiero po akceptacji tego planu przechodzę do Etapu 1 (event correctness i
persistence) z testami restartu/idempotencji/finality jako bramką.

---

## 10. Addendum — audyt persistence i testów (uzupełnienie Etapu 0)

Dodatkowy, wyłącznie read-only audyt struktury bazy i testów potwierdził:

- Fizyczna baza `ml/data/ml_events.sqlite3`: `copy_signals=92762`,
  `copy_watchlist=26`, `wallet_snapshots=1050`, **`wallet_baselines=0`**.
  `wallet_baselines` ma tabele i helpery, ale żaden writer produkcyjny —
  potwierdzenie B11. `PRAGMA user_version=0`; wersjonowanie odbywa się przez
  stałe modułowe (`COPY_VERSION=1`, `WALLET_VERSION=1`,
  `SCHEMA_VERSION=2`), nie przez migracje wersjonowane.
- `copy_signals` ma już 8 kolumn dodanych `ALTER TABLE` za `raw_json`.
  Nowe zmiany muszą pozostać addytywne; nie wolno tworzyć UNIQUE na starym
  `dedup_key` bez weryfikacji 92 tys. istniejących wierszy.
- Brak `COPY_TRADING_ENABLED` jako globalnego kill switcha; jedynym
  przełącznikiem jest `COPY_AUTO_COPY` (`YES`) i brakuje audytu zmian flag.
- `max_age` w detektorze domyślnie 300 s, podczas gdy wcześniejszy brief
  wymagał 60 s — nowy `max_event_age_seconds` musi mieć bezpieczny default.
- Inwentarz testów: `tests/` 7 plików / 62 testy, `ml/tests/` 38 plików /
  515 testów; wszystkie offline (temp DB, mocki), bez niezamockowanych
  wywołań sieci. Żaden test nie sprawdza wprost, że copy path nie podpisuje.
- Brak kroku backupu przed migracjami w istniejących skryptach
  (`ml/migrate_add_*.py`) — nowe migracje nie mogą kasować danych; backup
  wykonuje użytkownik poza repozytorium.

Źródło: wynik dodatkowego audytu persistence/tests (bez uruchamiania testów,
bez modyfikacji plików). Nie zmienia wniosków bramkowych powyżej.
