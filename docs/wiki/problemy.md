# Rozwiązywanie problemów

[← wiki](README.md)

## Komunikaty w logu

| Log | Znaczenie |
|---|---|
| `WEJŚCIE` / `WYJŚCIE` | transakcja papierowa |
| `bezpieczeństwo -> (False, ...)` | token odrzucony |
| `PAMIĘĆ blokuje` | podobny układ przynosił straty |
| `[SIZING-REDUCE]` / `[SIZING-REJECT]` | pozycja zmniejszona albo odrzucona |
| `[GAP]` | wyjście gorsze niż poziom stopa |
| `[czas] etap: N s` | etap pętli trwał co najmniej sekundę |
| `[WATCHDOG]` | brak postępu od 180 s, obok jest stos wątku |
| `Timeout (` | jeden obrót pętli trwa ponad 15 min, zrzut wszystkich wątków |
| `429` | limit zapytań dostawcy |

## Bot stoi

Szukaj `[WATCHDOG]` i `Timeout (` **przed** restartem, bo restart `webui` kasuje log z panelu.
Dostaniesz też powiadomienie „bot stoi”, jeśli masz włączone ntfy. Strażnik tylko zgłasza, nie
restartuje bota.

## Nie otwiera pozycji

Często to poprawne zachowanie. Sprawdź po kolei:

- czy pule przechodzą `MIN_LIQ` i `MIN_AGE_MIN` (widok „Skaner”),
- czy tryb adaptacyjny nie jest w `WAIT` (linia `[adaptive]`),
- czy portfel demo ma wolne środki,
- czy nie blokuje pamięć albo limit poślizgu,
- czy działają API (linie `Skan ...`).

## `429` i długie pauzy

Zwiększ `SCAN_SEC` lub `OBSERVER_TICK_SEC`, dodaj klucze API. Gdy GeckoTerminal odmawia, część
danych przychodzi z DexScreener.

## Start

- `Set POSTGRES_PASSWORD` — ustaw je w `.env` obok `docker-compose.yml`.
- Port 8765 zajęty — zmień lewą część mapowania w sekcji `ports:`.
- Pusty panel tuż po starcie — poczekaj chwilę, potem `docker compose logs webui`.

## Strata w LIVE

Zatrzymaj bota, obejrzyj historię LIVE w panelu i `dex_state.json`. Nie uruchamiaj ponownie bez
analizy. Kill switch blokuje nowe wejścia, ale nie cofa strat.
