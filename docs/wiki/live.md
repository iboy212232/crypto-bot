# LIVE — prawdziwe pieniądze

[← wiki](README.md)

Możesz stracić wszystko, co jest na portfelu bota.

## Blokada

Nowe wejścia LIVE są **zablokowane w kodzie** (`live_gate.LIVE_ENTRIES_APPROVED = False`). Nie da
się tego zmienić przez `.env`. `main()` ostrzega też o znanym błędzie automatycznej sprzedaży,
więc istniejące pozycje trzeba nadzorować ręcznie.

## Kolejność wdrożenia

Pełny opis: [runbook](../LIVE_ROLLOUT_RUNBOOK.md).

1. Co najmniej tydzień w `quote`. Raport shadow porównuje papier z prawdziwymi wycenami:
   `docker compose exec webui python tools/shadow_report.py`. Gdy ponad połowa wycen jest gorsza
   niż papier, papierowi nie można ufać.
2. Osobny portfel z małą kwotą, klucz Jupitera i najlepiej własny RPC.
3. `docker compose exec webui python live_check.py` — popraw wszystko, co czerwone.
4. `LIVE_MODE=live` (w `docker-compose.yml`), `LIVE_CONFIRM=YES`, `LIVE_STAGE=1`, `LIVE_ARM`.
5. Dopiero potem świadomie otwórz blokadę w `live_gate.py` i przebuduj obraz.

## Etapy

`LIVE_STAGE` włącza drabinę limitów w SOL (etap 1: 0.02 na pozycję, 1 otwarta, strata 0.05).
`.env` może limity tylko zaostrzyć. Po 20 czystych transakcjach bot proponuje awans, a Ty
potwierdzasz go w panelu. Przekroczony limit albo nieudana sprzedaż cofa o etap.

## Limity

| Zmienna | Domyślnie | Co robi |
|---|---|---|
| `TRADE_SOL` | 0.05 | rozmiar pozycji |
| `LIVE_MAX_OPEN` | 2 | otwartych pozycji |
| `MAX_LIVE_LOSS_SOL` | 0.15 | łączna strata netto |
| `MAX_DAILY_LOSS_SOL` | 0.10 | strata dzienna (zeruje się o północy) |
| `MAX_LIVE_DRAWDOWN_SOL` | 0.10 | spadek od szczytu |
| `MAX_POS_LOSS_SOL` | 0.05 | strata jednej pozycji |
| `HARD_LIMIT_CLOSE_ALL` | true | przy limicie zamknij wszystko |
| `LIVE_MIN_SOL` | 0.02 | bufor na opłaty |
| `MAX_EXIT_SLIPPAGE_BPS` | 1500 | sufit poślizgu przy ponawianiu sprzedaży |
| `ORDER_SLIPPAGE_BPS` | puste | puste = automatyczny |
| `PRIORITY_FEE_LAMPORTS` | puste | górny limit priority fee na transakcję (maks. 4000000 = 0.004 SOL); puste = dobiera Jupiter |

Portfel: `SOLANA_KEYPAIR_PATH` (plik JSON, `chmod 600`) albo `WALLET_PRIVATE_KEY`.

## Wyjścia LIVE

Co 5 s na wycenie Jupitera: czas, zawalenie płynności, stop, trailing, target, twardy stop kwotowy.
Halt blokuje tylko nowe wejścia; otwarte pozycje są dalej pilnowane.

## Zasady, których nie wolno łamać

- Po błędzie kupna bot nie ponawia transakcji (mogła dojść), tylko sprawdza saldo.
- `POST /execute` nigdy nie jest ponawiany.
- Sprzedawane są tylko tokeny kupione przez bota.
- Papier i LIVE nie mieszają się.

## Reset kill switcha

Liczniki `live_net`, `live_peak`, `day_loss`, `halted`, `halt_reasons` siedzą w `dex_state.json`
i przetrwają restart. Po analizie strat zatrzymaj bota, zrób kopię pliku i wyzeruj je (`0`,
`false`, `[]`). Nie usuwaj reszty pliku.
