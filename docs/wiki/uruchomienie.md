# Uruchomienie i administracja

[← wiki](README.md)

## Wymagania

Docker z Compose v2 (minimum 2.20, najlepiej 2.24+) i internet. Do trybu `quote` nie potrzebujesz
Pythona, portfela ani kluczy API.

## Instalacja

```bash
git clone <adres-repozytorium> cryptobot
cd cryptobot
cp .env.example .env      # ustaw POSTGRES_PASSWORD
docker compose up -d --build
```

Panel: <http://127.0.0.1:8765>.

Stos z `docker-compose.yml`:

| Usługa | Rola |
|---|---|
| `webui` | panel; sam uruchamia proces bota (`GUI_AUTOSTART=1`) |
| `db` | PostgreSQL; bot używa go tylko po ustawieniu `DATABASE_URL`, domyślnie działa na SQLite |
| `ntfy` | serwer powiadomień na telefon (port 7777) |

`POSTGRES_PASSWORD` jest wymagane nawet wtedy, gdy bot nie korzysta z PostgreSQL.

## Codzienne komendy

```bash
docker compose up -d --build   # start albo aktualizacja po zmianie kodu
docker compose ps
docker compose logs -f webui   # logi panelu; logi bota są w panelu (widok „Logi”)
docker compose restart webui
docker compose down            # zatrzymuje wszystko, dane zostają
```

Odtworzenie kontenera `webui` czyści logi widoczne w panelu (są tylko w pamięci).

## Dane

Na hoście: `/DATA/AppData/cryptobot/data` (w kontenerze `/app/data`). Inne ścieżki zmienisz
w sekcji `volumes:` w `docker-compose.yml`.

| Plik | Zawartość |
|---|---|
| `trades.sqlite3` | ledger: historia transakcji PAPER i LIVE |
| `dex_state.json` | otwarte pozycje, zakończone pule, liczniki limitów LIVE |
| `ml_events.sqlite3` | decyzje, odrzucenia, pamięć, portfele, ML |
| `settings.sqlite3` | ustawienia zapisane w panelu |
| `.env` | ustawienia i klucze zapisane przez kreator w panelu |
| `dex_wallet.jsonl` | wpłaty do portfela demo |
| `dex_trails.jsonl` | ceny zamkniętych pozycji (wykres) |
| `dex_shadow.jsonl` | prawdziwe wyceny obok wejść papierowych |
| `ai_asks.jsonl`, `ai_verdicts.jsonl` | licznik i werdykty AI |
| `dex_execution.jsonl`, `dex_live_decisions.jsonl` | audyt LIVE |
| `backups/`, `archive/` | kopie i archiwum usuniętych transakcji |

`dex_trades.csv` i `dex_live_trades.csv` to dawny format. Import do ledgera:
`tools/import_paper_csv.py`, `tools/import_live_csv.py`.

## Kopie i reset

Panel → „Administracja”: kopia na żądanie oraz reset historii papierowej, danych ML albo ustawień
z panelu (zawsze z podglądem). Kopie automatyczne: `BACKUP_EVERY_HOURS` (0 = wyłączone),
katalog `BACKUP_DIR`. PostgreSQL nie jest tu kopiowany, a odtworzenie robisz ręcznie.

## Retencja

- `TRADE_RETENTION_DAYS` (0 = nic nie usuwaj): stare transakcje PAPER trafiają do archiwum.
- `WALLET_RETENTION_DAYS` (domyślnie 1): historia migawek śledzonych portfeli.

## Testy

Uruchamiaj w osobnym kontenerze bez wolumenu danych, żeby testy nie dotknęły prawdziwych plików:

```bash
docker compose build webui
docker run --rm -e PYTHONPATH=. cryptobot:latest python -m unittest discover -s tests
docker run --rm -e PYTHONPATH=. cryptobot:latest python -m unittest discover -s ml/tests
```

Testy sprawdzają zachowanie kodu, nie rentowność.

## Czego nie robić

- Nie uruchamiaj kilku botów na tym samym katalogu danych.
- Nie wystawiaj panelu do internetu.
- Nie commituj `.env` ani pliku portfela.
