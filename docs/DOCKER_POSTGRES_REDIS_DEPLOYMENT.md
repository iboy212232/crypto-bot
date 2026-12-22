# CryptoBot — Docker, bazy danych i backup

Aktualny `docker-compose.yml` ma dwie usługi: `webui` (panel + bot) i `ntfy`.
**Postgres i Redis zostały usunięte ze stacku**: kod ich nie używa. Poprzedni
plik z Postgresem jest w historii gita: `git show 1eb8a1f:docker-compose.old.yml`.

## 1. Gdzie są dane

Wszystko w jednym bind mouncie `/DATA/AppData/cryptobot/data` → `/app/data`:

| Plik | Co to |
|---|---|
| `/app/db/ml_events.sqlite3` | baza ML (SQLite, ~6,28 GB), osobny wolumen `/mnt/storage/cryptobot-db`, ścieżka z `CRYPTBOT_DB_PATH` |
| `dex_memory.json`, `dex_memory.jsonl` | pamięć i transakcje bota |
| `dex_state.json`, `dex_execution.jsonl` | stan i egzekucja |
| `dex_trades.csv`, `dex_live_trades.csv` | transakcje papierowe i LIVE |
| `models/` | modele ML (mount `/app/ml/models`) |
| `ntfy/` | cache serwera ntfy |

Bot używa **SQLite**. Przy pustym `DATABASE_URL` nie łączy się z żadnym Postgresem.

## 2. Zmienne

| Zmienna | Status | Zastosowanie |
|---|---|---|
| `GUI_BIND_ADDRESS` | opcjonalna | adres hosta dla portu panelu; domyślnie `127.0.0.1` |
| `GUI_AUTH_TOKEN` | zalecana | hasło użytkownika `cryptobot` i token Bearer do API panelu |
| `GUI_ALLOWED_HOSTS` | opcjonalna | dozwolone hosty panelu |
| `NTFY_BASE_URL`, `NTFY_BIND_ADDRESS` | opcjonalne | adres ntfy widoczny dla telefonu i bind na hoście |
| `NTFY_ENABLED`, `NTFY_TOPIC` | opcjonalne | domyślne dla świeżego wdrożenia; ustawienie z panelu ma pierwszeństwo |
| `DATABASE_URL` | **nieużywana** | puste = SQLite. Ustaw tylko świadomie (sekcja 3) |

Sekrety trzymaj w `.env` (jest w `.gitignore`), nigdy w repozytorium.

## 3. Postgres (opcjonalny, nieużywany)

Kod (`ml/ml_base/db.py`, `memory.py`) obsługuje Postgresa, gdy `DATABASE_URL`
(lub `SHARED_DATABASE_URL`) jest ustawiony. Ma to sens tylko dla kilku
instancji bota ze wspólną pamięcią. Przy jednej instancji SQLite jest prostszy
i wystarcza.

Żeby go włączyć, trzeba dodać serwis `postgres:16-alpine` do compose
(wzór: `git show 1eb8a1f:docker-compose.old.yml`), ustawić `POSTGRES_PASSWORD` i `DATABASE_URL`
oraz osobno zmigrować dane z SQLite. `ml/ml_base/db.py` wywołuje `init_schema()`
przy każdym `connect()`, więc **nigdy nie kieruj `DATABASE_URL` do bazy Market Data**.

Katalog `/DATA/AppData/cryptobot/postgres-new` na serwerze (pusty Postgres ze
starego stacku) oraz starszy `/DATA/AppData/cryptobot/postgres` nie są już
montowane. Zostają na dysku, dopóki ich ręcznie nie usuniesz.

## 4. Start i zatrzymanie

```bash
docker compose up -d --build    # panel i ntfy; bot startuje z panelem (GUI_AUTOSTART=1)
docker compose logs -f webui
docker compose down             # bez -v; dane są na dysku hosta
```

Przejście ze starego stacku: istniejący kontener `db` nie zniknie sam. Zatrzymaj go
ręcznie albo użyj `docker compose up -d --remove-orphans`.

Panel domyślnie jest na `http://127.0.0.1:8765`. Adres LAN ustawiasz przez
`GUI_BIND_ADDRESS`; bez `GUI_AUTH_TOKEN` każdy w LAN/Tailscale może sterować panelem.

## 5. Backup

Backup to kopia plików z `/DATA/AppData/cryptobot/data` przy zatrzymanym bocie
(SQLite z działającym zapisem może być niespójny). Panel ma też własny backup
w `settings_admin/maintenance.py`. Trzymaj kopie poza katalogiem danych aplikacji.

Backup sprzed migracji (Etap 2D-A, zweryfikowany, nieodtwarzany):

- Lokalizacja: `/mnt/storage/cryptobot-backups/pre-migration-20261127-225045/`
- Archiwum: `cryptobot-data.tar.zst` (1 380 583 791 B)
- SHA-256: `b2e7759f2b05abd9c204ac7a22d170e74186942349823b00cba4c0097e92caff`
- Źródło: `/DATA/AppData/cryptobot/data` (4 pliki, ~6,28 GB ML SQLite)
- Storage: mergerfs pod `/mnt/storage`, nie ZFS.

## 6. Rollback

1. `docker compose down` (bez `-v`).
2. `git show 1eb8a1f:docker-compose.old.yml > docker-compose.yml`
3. `docker compose up -d --build` (to przywraca też serwis `db` i wymaga `POSTGRES_PASSWORD`).
