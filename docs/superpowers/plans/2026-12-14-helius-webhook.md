# Webhook Helius dla kopiowania — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sygnały kopiowania z webhooka Helius zamiast odpytywania, plus wznawianie bota i webhooka po zatrzymaniu.

**Architecture:** Nowy moduł `helius_webhook.py` (odbiornik HTTP, parser transakcji `raw`, włączanie webhooka). Silnik dostaje `copy_webhook_tx`, który buduje migawki „przed/po" z treści transakcji i idzie tą samą ścieżką decyzji co `copy_tick`. Panel dostaje nadzorcę procesu bota.

**Tech Stack:** Python 3.12, biblioteka standardowa (`http.server`, `queue`, `hmac`), `requests`, `unittest`/pytest. Bez nowych zależności.

**Spec:** `docs/superpowers/specs/2026-12-14-helius-webhook-design.md`

## Global Constraints

- Żadnych prawdziwych transakcji; kopiowanie zostaje papierowe.
- Tylko `POST /helius`; `Authorization` przez `hmac.compare_digest`; limit treści 5 MB; 200 zaraz po zakolejkowaniu.
- Sekret, klucz API, URL z kluczem i treść żądań nigdy nie trafiają do logu.
- Zmienne: `HELIUS_WEBHOOK_SECRET`, `HELIUS_WEBHOOK_PORT`, `HELIUS_WEBHOOK_ID`.
- Wznawianie: 10 s, 30 s, 60 s, potem co 300 s; „Stop" z panelu zawsze respektowany.
- Commity bez dopisków o Claude (`CLAUDE.md`). Gałąź `feat/helius-webhook`. Komunikaty po polsku.
- Testy: `python -m pytest -q tests` — punkt odniesienia 575 passed, 4 failed (znane: ledger_durability, paper_trades file mode, shadow_wiring, wallet_tools stdin). `ml/tests` osobno.

## Review Focus

- Transakcji, której przetwarzanie się nie udało, Helius nie dostarczy ponownie (200 idzie przy zakolejkowaniu).
- Ta sama transakcja dostarczona dwa razy: jedna decyzja i jedno papierowe wykonanie (test w Task 2).
- Śmieci w treści (nie JSON, obiekt zamiast tablicy, brak `meta`): 400 lub pominięcie, wątek żyje (Task 1 i 3).
- Śledzony portfel tylko wymieniony w cudzej transakcji: zero sygnałów (Task 1).
- Ustawiony sekret, ale zajęty port albo brak portu: odpytywanie działa dalej, błąd w logu (Task 3).
- Restart ustawień w panelu nie ściga się z nadzorcą i nie daje dwóch procesów (Task 4).

---

### Task 1: Parser transakcji `raw`

**Files:** Create `helius_webhook.py`, `tests/test_helius_webhook.py`

**Interfaces — Produces:**
`snapshots(tx: dict, watched: set[str]) -> list[tuple[dict, dict]]` — pary `(previous, current)` dla śledzonych adresów, którym zmienił się stan tokenów. `signature(tx: dict) -> str | None`.

Obie migawki: `address`, `holdings` (`mint`, `ui_amount` = `uiAmountString`, `amount`, `decimals`; kilka kont jednego mintu zsumowane), `timestamp` = `blockTime`, `provider="helius_webhook"`, `data_quality="ok"`, `finality_status="confirmed"`. `current` dodatkowo `latest_signature`, `latest_slot`, `block_time`. Bez `tx_count_24h`.

- [ ] **Step 1: Test**

```python
def bal(owner, mint, ui):
    return {"owner": owner, "mint": mint,
            "uiTokenAmount": {"amount": ui, "decimals": 0, "uiAmountString": ui}}

def tx(pre, post, err=None, sig="S1", ts=1000):
    return {"blockTime": ts, "slot": 5, "transaction": {"signatures": [sig]},
            "meta": {"err": err, "preTokenBalances": pre, "postTokenBalances": post}}

class ParserTests(unittest.TestCase):
    def pairs(self, pre, post, **kw):
        return hw.snapshots(tx(pre, post, **kw), {W})

    def test_buy(self):
        prev, cur = self.pairs([], [bal(W, "M", "7")])[0]
        self.assertEqual(prev["holdings"], [])
        self.assertEqual(cur["holdings"][0]["ui_amount"], "7")
        self.assertEqual((cur["timestamp"], cur["latest_signature"]), (1000, "S1"))

    def test_close_and_partial_sell(self):
        self.assertEqual(self.pairs([bal(W, "M", "7")], [])[0][1]["holdings"], [])
        cur = self.pairs([bal(W, "M", "7")], [bal(W, "M", "2")])[0][1]
        self.assertEqual(float(cur["holdings"][0]["ui_amount"]), 2.0)

    def test_two_accounts_of_one_mint_are_summed(self):
        cur = self.pairs([], [bal(W, "M", "1"), bal(W, "M", "2")])[0][1]
        self.assertEqual(float(cur["holdings"][0]["ui_amount"]), 3.0)

    def test_ignored(self):
        self.assertEqual(self.pairs([], [bal("other", "M", "7")]), [])
        self.assertEqual(self.pairs([], [bal(W, "M", "7")], err={"x": 1}), [])
        self.assertEqual(self.pairs([bal(W, "M", "7")], [bal(W, "M", "7")]), [])
        for junk in ({}, {"meta": None}, "x", None):
            self.assertEqual(hw.snapshots(junk, {W}), [])
```

- [ ] **Step 2:** `python -m pytest -q tests/test_helius_webhook.py` → FAIL (brak modułu).
- [ ] **Step 3:** Zaimplementuj w `helius_webhook.py`. Brak `blockTime` → pusta lista (inaczej limit wieku nie działa).
- [ ] **Step 4:** Ten sam test → PASS.
- [ ] **Step 5:** `git add helius_webhook.py tests/test_helius_webhook.py && git commit -m "webhook: parser transakcji raw Helius"`

### Task 2: Silnik przyjmuje transakcję z webhooka

**Files:** Modify `dex_bot.py` (`copy_tick`, ~3288–3318; `Engine.__init__` ~1120), `ml/ml_base/copy_trading.py` (`check_wallet_atomic` ~1741, `record_copy_batch` ~1050); Test `tests/test_helius_webhook.py`

**Interfaces**
- Consumes: `hw.snapshots`, `hw.signature`.
- Produces: `Engine.copy_webhook_tx(tx: dict) -> list` (sygnały); `Engine._copy_act(addr: str, signals: list) -> None`.
- `check_wallet_atomic(..., persist_snapshot: bool = True)` i `record_copy_batch(..., persist_snapshot: bool = True)`; `False` → nie woła `_insert_wallet_snapshot` (częściowa migawka nie może trafić do bazy, z której czyta odpytywanie).

- [ ] **Step 1: Test** — `Engine(persist=False)` z `CopyTrader(db_path=<plik tymczasowy>)` i jednym adresem na liście; `_copy_act` podmienione na `MagicMock`; `tx(..., ts=time.time())`.

```python
    def test_buy_makes_one_signal_and_redelivery_does_nothing(self):
        t = tx([], [bal(W, MINT, "7")], ts=time.time())
        first = self.engine.copy_webhook_tx(t)
        self.assertEqual([s.action for s in first], [ct.ACTION_BUY])
        self.assertEqual(self.engine.copy_webhook_tx(t), [])
        self.engine._copy_act.assert_called_once()
        self.assertIsNone(wallet.latest_wallet_snapshot(W, db_path=self.db))

    def test_old_event_gives_no_signal(self):
        t = tx([], [bal(W, MINT, "7")], ts=time.time() - 120)
        self.assertEqual(self.engine.copy_webhook_tx(t), [])
```

- [ ] **Step 2:** Uruchom → FAIL.
- [ ] **Step 3:** Wytnij blok decyzji i papierowego wykonania z `copy_tick` do `_copy_act` (bez zmiany zachowania). `copy_webhook_tx`: podpis już w `self._copy_seen_sigs` (`deque(maxlen=2000)`) → `[]`; ustaw `auto_copy` i `confidence_min` jak `copy_tick`; dla każdej pary `check_wallet_atomic(cur, prev, baseline_ts=prev["timestamp"], max_event_age_sec=COPY_MAX_EVENT_AGE_SEC, max_snapshot_gap_sec=COPY_MAX_SNAPSHOT_GAP_SEC, persist_snapshot=False)`, potem `_copy_act`. Restart bota nie wymaga trwałej deduplikacji: stare powtórki odrzuca limit 60 s.
- [ ] **Step 4:** `python -m pytest -q tests/test_helius_webhook.py tests/test_copy_timeout_multi.py tests/test_copy_thread.py` → PASS; `python -m pytest -q ml/tests/test_copy_trading.py` → PASS.
- [ ] **Step 5:** Commit `copy: sygnały z transakcji webhooka, bez zapisu częściowej migawki`.

### Task 3: Odbiornik i start w bocie

**Files:** Modify `helius_webhook.py`, `dex_bot.py` (obok `_start_copy_thread` ~3385 i `main` ~3498), `.env.example`; Test `tests/test_helius_webhook.py`

**Interfaces**
- Produces: `hw.serve(port: int, secret: str, handle: Callable[[dict], None], host="0.0.0.0") -> ThreadingHTTPServer` (dwa wątki demony: serwer i konsument `queue.Queue(maxsize=1000)`); `dex_bot._start_copy_source(eng) -> str` (`"webhook"` | `"polling"`).

- [ ] **Step 1: Test** — `serve(0, "s3cret", seen.append, host="127.0.0.1")`, żądania przez `requests`.

```python
    def test_auth_and_limits(self):
        self.assertEqual(post("/helius", [{}], auth=None), 401)
        self.assertEqual(post("/helius", [{}], auth="nope"), 401)
        self.assertEqual(post("/other", [{}]), 404)
        self.assertEqual(post_raw(b"not json"), 400)
        self.assertEqual(post_raw(b"{}"), 400)                 # nie tablica
        self.assertEqual(post_length(6 * 1024 * 1024), 413)

    def test_events_reach_handler_and_errors_do_not_kill_consumer(self):
        # handle rzuca dla pierwszego elementu
        self.assertEqual(post("/helius", [{"n": 1}, {"n": 2}]), 200)
        self.assertEqual(wait_for(seen, 1), [{"n": 2}])

    def test_source_selection(self):
        # brak sekretu -> "polling" i _start_copy_thread; sekret+port -> "webhook", bez wątku;
        # sekret bez portu lub zajęty port -> log ERROR i "polling"
```

- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Zaimplementuj. `Authorization` musi być równe sekretowi (to samo wpisuje się w `authHeader`). `log_message` wyciszony. Pełna kolejka → ostrzeżenie. `handle` = `eng.copy_webhook_tx` w `COPY_HEARTBEAT.timed("copy")`. W `main` zamień `_start_copy_thread(eng)` na `_start_copy_source(eng)` i zaloguj wynik. Dopisz trzy zmienne do `.env.example`.
- [ ] **Step 4:** → PASS; `python -m pytest -q tests` → jak punkt odniesienia plus nowe testy.
- [ ] **Step 5:** Commit `webhook: odbiornik w bocie zamiast odpytywania portfeli`.

### Task 4: Panel wznawia bota

**Files:** Modify `gui/app.py` (`Bot` ~1855, restart ~2113, `/api/start|stop` ~2532, `main` ~2692), `settings_admin/notify.py` (`EVENTS`); Test `tests/test_bot_supervisor.py`

**Interfaces — Produces:**
`Bot.set_desired(bool)`, `Bot.desired() -> bool` (plik `bot_desired.json` obok `STATE_FILE`); `Bot.restart()` (stop+start pod `RLock`); `Bot.supervise(now: float) -> bool` (jedno sprawdzenie, `True` gdy wystartował); zdarzenie `"bot_restarted": (4, False)`.

- [ ] **Step 1: Test** — `path`/`STATE_FILE` na katalog tymczasowy, `Bot.start`, `running`, `external_pids` podmienione.

```python
    def test_restarts_with_backoff_only_when_desired(self):
        bot.set_desired(False); self.assertFalse(bot.supervise(0))
        bot.set_desired(True)
        self.assertFalse(bot.supervise(0))        # pierwsza próba po 10 s
        self.assertTrue(bot.supervise(10))
        # ten sam martwy proces: kolejne odstępy 30, 60, 300, 300
    def test_desired_survives_new_instance(self): ...   # set_desired(True); app.Bot().desired() is True
    def test_running_over_600s_resets_backoff(self): ...
    def test_external_bot_is_not_duplicated(self): ...  # external_pids() == [1] -> False
```

Do tego test HTTP w stylu `tests/test_gui_auth.py`: `/api/start` ustawia `desired()`, `/api/stop` je czyści.

- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Zaimplementuj. `set_desired` tylko w handlerach `/api/start`, `/api/stop` i przy `GUI_AUTOSTART=1`; **nie** w `Bot.stop` (używa go restart i zamykanie panelu). Wątek demon w `main` co 5 s woła `supervise(time.monotonic())`; po wznowieniu `notify.emit("bot_restarted", ...)` w `try`.
- [ ] **Step 4:** `python -m pytest -q tests` → jak punkt odniesienia plus nowe.
- [ ] **Step 5:** Commit `panel: wznawianie bota po awarii i restarcie kontenera`.

### Task 5: Włączanie wyłączonego webhooka

**Files:** Modify `helius_webhook.py`, `dex_bot.py` (`_start_copy_source`); Test `tests/test_helius_webhook.py`

**Interfaces — Produces:** `hw.api_key(rpc_url: str) -> str | None` (parametr `api-key`, tylko host `*.helius-rpc.com`); `hw.ensure_active(webhook_id: str, key: str) -> str` (`"active"` | `"enabled"` | `"unknown"` | `"error"`); w trybie webhook wątek woła je przy starcie i co 3600 s, gdy jest `HELIUS_WEBHOOK_ID`.

- [ ] **Step 1: Test** — `requests.get/patch` podmienione: `active: True` → brak PATCH; `active: False` → jeden PATCH z `{"active": True}`; brak pola `active` → `"unknown"`, brak PATCH; wyjątek zawierający URL z kluczem → `"error"` i klucz nie występuje w `assertLogs`.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** `GET`/`PATCH https://mainnet.helius-rpc.com/v0/webhooks/{id}?api-key=...`, timeout 10 s; log tylko typ wyjątku i status. Klucz z `SOLANA_RPC`.
- [ ] **Step 4:** → PASS; cały `tests/` jak punkt odniesienia plus nowe.
- [ ] **Step 5:** Commit `webhook: włączanie wyłączonego webhooka`.

---

## Wdrożenie (każdy krok po zgodzie użytkownika)

1. Merge do `main`, push.
2. Serwer: otaguj obraz `cryptobot:rollback-<sha>`, zbuduj, `docker compose up -d --no-build webui`. Bez sekretu bot dalej odpytuje. Użytkownik raz klika „Start" (zapisuje, że bot ma działać).
3. Użytkownik: `HELIUS_WEBHOOK_SECRET` i `HELIUS_WEBHOOK_PORT=8766` w `/app/data/.env`; w `docker-compose.yml` (na serwerze `compose.yaml`, edytuje użytkownik) usługi `webui` port `"127.0.0.1:8766:8766"`; `docker compose up -d --no-build webui`.
4. Funnel: `tailscale funnel --bg --https=8443 http://127.0.0.1:8766`. Sprawdź z zewnątrz: POST bez nagłówka → 401.
5. Użytkownik w panelu Helius: webhook `raw`, tylko udane transakcje, URL `https://host.example.ts.net:8443/helius`, `authHeader` = sekret, adresy z listy; potem `HELIUS_WEBHOOK_ID` w `.env` i restart bota.
6. Sprawdź w logu: tryb `webhook`, pierwsze prawdziwe zdarzenie sparsowane (format znamy tylko z dokumentacji), nazwa pola `active` w odpowiedzi API.
7. Pomiar kosztu włączenia: zatrzymaj bota, spisz licznik kredytów, wyłącz i włącz webhook, porównaj.
8. Po dobie: licznik kredytów wobec szacunku 170 tys./mies.

Wycofanie: usuń `HELIUS_WEBHOOK_SECRET` i odtwórz kontener `docker compose up -d --no-build --force-recreate webui` (wraca odpytywanie; restart bota nie wystarcza, bo panel przekazuje botowi własne środowisko; zmiana sekretu tak samo); wyłącz webhook w panelu Helius; `tailscale funnel --https=8443 off`.
