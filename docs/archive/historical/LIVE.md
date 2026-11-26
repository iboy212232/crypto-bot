# LIVE — uruchomienie bota na prawdziwe środki (Jupiter)

Ten dokument opisuje, jak przejść z papieru na realne transakcje i co bot
faktycznie robi. **Najpierw przeczytaj sekcję „Czym to nie jest”.**

## Czym to nie jest

Bot **nie jest snajperem**. Wejścia wyznacza skaner (GeckoTerminal, albo
GMGN jeśli ustawisz GMGN_API_KEY) co
`SCAN_SEC=150 s`, więc token zobaczysz po fakcie. Real-time jest tylko wyjście:
prawdziwe pozycje są pilnowane co `LIVE_TICK_SEC=5 s` na wykonalnych wycenach
Jupitera (stop / trailing / czas / zawalenie płynności).

Jeśli chcesz wejścia w sekundach, potrzebujesz strumienia zdarzeń z RPC
(Helius/Yellowstone gRPC albo `logsSubscribe` na programie pump.fun) i własnej
logiki budowania transakcji. To osobny projekt — obecna architektura się do
tego nie nadaje i nie udaje, że nadaje.

## 1. Portfel

Użyj **osobnego** portfela z kwotą, którą możesz stracić w całości.

```bash
solana-keygen new -o ~/.config/solana/bot.json
chmod 600 ~/.config/solana/bot.json
solana address -k ~/.config/solana/bot.json
```

Wyślij na niego SOL: `TRADE_SOL * LIVE_MAX_OPEN + LIVE_MIN_SOL` + zapas na
opłaty sieciowe (kilka transakcji to ułamek centa, ale priority fee bywa wyższe
przy zatłoczeniu).

## 2. Klucz Jupitera i RPC

- Klucz: https://developers.jup.ag/portal — bez niego limit to **0,5 zapytania/s**
  (wspólne dla całej organizacji). Przy dwóch pozycjach i ticku 5 s to za mało.
  Darmowy plan (1 RPS) wystarcza na start.
- RPC: publiczny `api.mainnet-beta.solana.com` wystarcza do odczytu sald, ale
  bywa niestabilny. Helius/QuickNode daje spokój.

## 3. Konfiguracja

```bash
cp .env.example .env
```

Minimalny start w trybie tylko do odczytu:

```dotenv
LIVE_MODE=quote
JUPITER_API_KEY=...
SOLANA_RPC=https://...
```

Potem, gdy wszystko działa:

```dotenv
LIVE_MODE=live
LIVE_CONFIRM=YES
SOLANA_KEYPAIR_PATH=/home/ty/.config/solana/bot.json
TRADE_SOL=0.02
LIVE_MAX_OPEN=1
MAX_LIVE_LOSS_SOL=0.05
```

## 4. Preflight

```bash
./venv/bin/python live_check.py
```

Sprawdza konfigurację, uprawnienia pliku klucza, RPC, wycenę SOL→USDC,
koszt natychmiastowego wyjścia, oraz czy stan bota zgadza się z saldem tokenów.
Kod wyjścia 1 = nie uruchamiaj live.

Opcjonalny realny test kupna i sprzedaży (Twoje środki, mała kwota):

```bash
./venv/bin/python live_check.py --trade --amount 0.005 --i-understand
```

## 5. Pierwsze uruchomienie

1. `LIVE_MODE=quote` na 30–60 minut. W logach zobaczysz `[ramię] Jupiter ...`
   z `round_trip` i routerem — to dowód, że wyceny i anty-honeypot działają.
2. `LIVE_MODE=live`, ale z `LIVE_ARM=momentum_fast` i `TRADE_SOL=0.01`, żeby
   obejść próg championa i zobaczyć jedną prawdziwą transakcję end-to-end.
3. Dopiero potem usuń `LIVE_ARM` i pozwól traded tylko championowi
   (wymaga 30 papierowych transakcji i dodatniej średniej).

## 6. Co bot robi z pieniędzmi

Wejście prawdziwe następuje tylko gdy **wszystkie** warunki są spełnione:

- `LIVE_MODE=live`, `LIVE_CONFIRM=YES`, saldo ≥ `TRADE_SOL + LIVE_MIN_SOL`,
- ramię jest championem (albo `LIVE_ARM`),
- liczba otwartych realnych pozycji < `LIVE_MAX_OPEN`,
- `live_net > -MAX_LIVE_LOSS_SOL` (kill switch),
- `check_entry` przepuścił token (round-trip ≥ `ROUNDTRIP_MIN`, domyślnie 92%),
- doradca AI nie zawetował (jeśli `AI_MODE=veto`).

Jeśli ustawiono `GMGN_API_KEY`, brak raportu bezpieczeństwa GMGN lub błąd API
odrzuca token (fail-closed). Gdy GMGN nie jest skonfigurowany, jego kontrola
jest pomijana; twarde cechy mintu, RugCheck i kwotowanie Jupitera nadal działają.
Żadna z tych kontroli nie gwarantuje, że token jest bezpieczny.

Wyjście realne: target, stop, trailing, limit czasu lub zawalenie płynności —
liczone na wykonalnej wycenie Jupitera, nie GeckoTerminal. Przy nieudanej sprzedaży bot próbuje ponownie w
następnym ticku, zwiększając slippage: 200 → 400 → 800 → 1500 bps
(`MAX_EXIT_SLIPPAGE_BPS`).

Jakość wykonania LIVE trafia do `dex_execution.jsonl`: zapisuje router, drogę
wysyłki, czas, wycenę i wynik zwrócony przez `/execute`. Jito potwierdza
transakcję on-chain, ale bieżąca integracja nie pobiera faktycznej kwoty tokenów
z historii transakcji; takie wpisy są wyraźnie oznaczone jako estymaty, nie jako
zrealizowany slippage. Telemetria nie steruje handlem.

## 7. Niezmienniki bezpieczeństwa (nie usuwaj ich)

- Po błędzie kupna bot **nie ponawia** transakcji (mogła dojść). Czeka 2 s,
  porównuje saldo tokena przed/po i tylko wtedy uznaje pozycję za realną.
- Sprzedaje `min(real_qty, faktyczne saldo)` — nigdy nie rusza tokenów, które
  były w portfelu przed botem.
- Po restarcie `reconcile()` porównuje stan z saldem; brak tokenów = strata
  `brak-tokenów` i obciążenie `live_net`.
- `dex_live_trades.csv` to jedyne źródło prawdy o realnych wynikach;
  `dex_trades.csv` to papier i nie mieszają się.
- `_request` nie ponawia `POST /execute` — ponowienie mogłoby wysłać
  transakcję dwa razy.

## 8. Koszty, o których trzeba wiedzieć

| Sytuacja | Opłata Jupitera |
|---|---|
| JUP, stablecoiny | 0 bps |
| SOL ↔ stablecoin | 2 bps |
| LST ↔ stablecoin | 5 bps |
| reszta | 10 bps |
| token < 24 h | 50 bps |

Do tego poślizg, priority fee i spread routera. Dlatego `ROUNDTRIP_MIN=0.92`:
token, który przy natychmiastowym wyjściu oddaje mniej niż 92%, jest odrzucany
jeszcze przed wejściem.

## 9. Kill switch

`MAX_LIVE_LOSS_SOL` liczy się narastająco w `dex_state.json` (`live_net`) i
przetrwa restart. Po przekroczeniu progu nowe realne wejścia są wyłączone, ale
otwarte pozycje nadal są zamykane.

Reset (świadomie, po analizie `dex_live_trades.csv`):

```bash
python - <<'PY'
import datetime as dt
import json

path = "dex_state.json"
with open(path, encoding="utf-8") as fh:
    state = json.load(fh)

state["live_net"] = 0.0
state["live_peak"] = 0.0
state["day_loss"] = 0.0
state["halted"] = False
state["halt_reasons"] = []
state["day"] = dt.date.today().isoformat()

with open(path, "w", encoding="utf-8") as fh:
    json.dump(state, fh)
PY
```

Na Windows (PowerShell) ten sam kod uruchomisz tak:

```powershell
@'
import datetime as dt
import json

path = "dex_state.json"
with open(path, encoding="utf-8") as fh:
    state = json.load(fh)

state["live_net"] = 0.0
state["live_peak"] = 0.0
state["day_loss"] = 0.0
state["halted"] = False
state["halt_reasons"] = []
state["day"] = dt.date.today().isoformat()

with open(path, "w", encoding="utf-8") as fh:
    json.dump(state, fh)
'@ | python -
```

Reset to świadoma decyzja: najpierw przejrzyj `dex_live_trades.csv` i ustal
przyczynę strat. Snippet zeruje `live_net`, `live_peak`, `day_loss` i `halted`,
więc odblokowuje wszystkie trzy limity. Limit dzienny i tak zeruje się
automatycznie o północy; limity netto i drawdown wymagają tego resetu.
Wyzerowanie liczników nie usuwa historii transakcji ani otwartych pozycji
z `dex_state.json`.

## 10. Co obserwować

- logi: `[LIVE] KUPNO/SPRZEDAŻ`, `[LIVE] limit straty osiągnięty`,
  `[LIVE] transakcja jednak weszła`,
- `dex_live_trades.csv`: `sol_in`, `sol_out`, `pnl_sol`, `reason`, `sig`,
- `ai_review.md` (tryb `review`),
- `live_check.py` po każdej przerwie w działaniu.

## 11. Typowe problemy

| Objaw | Przyczyna | Co zrobić |
|---|---|---|
| `429` / długie pauzy | limit Jupitera | klucz API, `JUPITER_RPS=1` |
| `401` | zły klucz | nowy z portalu |
| `round-trip 0.xx < 0.92` | honeypot / 50 bps / brak trasy | zostaw, bot dobrze zrobił |
| `brak tokenów do sprzedaży` | ręczna sprzedaż / rug | bot zamknie pozycję jako stratę |
| `Za mało SOL` | bufor + pozycja | doładuj albo zmniejsz `TRADE_SOL` |
| `transaction: ""` | brak trasy do zbudowania tx | sprawdź `errorCode` w logu |

## 12. Doradca AI

`ai_advisor.py` jest opcjonalny i **nigdy nie dotyka portfela**. Tryby:

- `off` — domyślnie,
- `veto` — model może zablokować realne wejście (papier leci dalej),
- `review` — co godzinę pisze `ai_review.md` z analizą transakcji.

```dotenv
AI_MODE=veto
AI_ADVISOR_URL=https://api.openai.com/v1/chat/completions
AI_ADVISOR_KEY=...
AI_ADVISOR_MODEL=gpt-4o-mini
AI_FAIL_MODE=open
AI_MAX_CALLS_H=30
```

Zabezpieczenia: analiza w tle (nie blokuje pętli), timeout 20 s, budżet
30 zapytań/h, audyt w `ai_audit.jsonl`, dane tokena w bloku `<dane>` z
instrukcją, że to niezaufany tekst (prompt injection).

Czego AI nie zrobi: nie poprawi cięcia na poziomie ticku (model jest wolniejszy
niż rynek i nie widzi order booka), nie zastąpi backtestu. Realna wartość to
odsiewanie śmieci (honeypot, wash trading) i analiza po fakcie.

## Jito bundles (opcjonalne)

Ustaw `JITO_ENABLED=true` + `JITO_TIP_LAMPORTS=100000` (0.0001 SOL) w `.env`,
żeby swapy szły przez Jito block engine z tipem zamiast przez Jupiter /execute.
Przyspiesza lądowanie w zatłoczonych blokach. Działa tylko dla standardowych
tras (nie JupiterZ/RFQ - wtedy automatyczny fallback na /execute). Tip jest
dodatkowym kosztem (~0.0001 SOL/tx). Jeśli bundle nie potwierdzi się w 30 s,
bot traktuje transakcję jako niejednoznaczną i NIE ponawia (sprawdza saldo).
