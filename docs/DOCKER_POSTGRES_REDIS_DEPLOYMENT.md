# CryptoBot — Docker + PostgreSQL + Redis (przygotowanie, bez wdrożenia)

Dokument opisuje **przygotowaną konfigurację** w `docker-compose.yml` oraz
kontrat zmiennych w `.env.example` (stan po korekcie 2B.1). Nic z poniższego
nie zostało uruchomione na etapie przygotowania: nie startowano kontenerów,
nie restartowano usług, nie łączono się z bazami ani Redis.

## 1. Architektura i przenośność

- `db` — PostgreSQL 16, trwały magazyn **Market Data**.
- `redis` — przygotowana usługa infrastrukturalna dla przyszłego limitra,
  backoffu, in-flight deduplikacji, cache i koordynacji. **Nie jest źródłem
  prawdy**; dane trwałe zostają w PostgreSQL. Obecny bot jeszcze z niego nie
  korzysta, więc awaria Redis nie może blokować startu bota.
- `bot` i `webui` — mają dostęp do obu usług przez nazwy serwisów Docker
  (`db`, `redis`) w domyślnej, izolowanej sieci projektu Compose. `bot`
  zachowuje wyłącznie zależność od healthy `db`.
- Brak `network_mode: host`, brak `ports:` dla `db` i `redis`. Jedynym
  publikowanym portem pozostaje istniejący port WebGUI, domyślnie zbindowany
  na `127.0.0.1:8765` przez `GUI_BIND_ADDRESS`.
- `name: ${COMPOSE_PROJECT_NAME:-cryptobot}` nadaje projektowi jawną nazwę,
  żeby kontenery nie kolidowały z innymi stackami na tym samym hoście.
  W razie kolizji operator ustawia inną nazwę w środowisku wdrożenia.
- Konfiguracja nie zawiera adresów IP, nazw hostów, ścieżek konkretnego NAS-a
  ani nazw obcych stacków.

Istniejące zachowania zachowane: obraz `cryptobot:latest` z `Dockerfile`,
`init: true`, `restart: unless-stopped`, `pid: service:bot` dla panelu,
zależność `webui` od `bot`, `LIVE_MODE: off` oraz wszystkie zmienne
`DEX_*` wskazujące na `/app/data`.

## 2. Kontrat zmiennych (tylko nazwy i status)

| Zmienna | Status | Zastosowanie |
|---|---|---|
| `COMPOSE_PROJECT_NAME` | opcjonalna | Nazwa projektu Compose; izolacja od innych stacków |
| `POSTGRES_DB` | opcjonalna | Baza kontenera PostgreSQL |
| `POSTGRES_USER` | opcjonalna | Użytkownik kontenera PostgreSQL |
| `POSTGRES_PASSWORD` | **wymagana** | Hasło kontenera; Compose odmawia startu, jeśli nie jest ustawione |
| `DATABASE_URL` | opcjonalna | Wyłącznie ML/pamięć wspólna. Puste = lokalny SQLite |
| `MARKET_DATA_DATABASE_URL` | opcjonalna | Przyszły osobny DSN dla Market Data; obecny kod go nie używa |
| `REDIS_URL` | opcjonalna | Adres Redis dla aplikacji; domyślnie wewnętrzna sieć projektu |
| `REDIS_PASSWORD` | opcjonalna | Hasło Redis dla przyszłego klienta; przekazywane też do `bot`/`webui` jako kontrat, obecnie nieodczytywane |
| `GUI_BIND_ADDRESS` | opcjonalna | Adres hosta dla portu panelu; domyślnie `127.0.0.1` |
| `GUI_AUTH_TOKEN` | do zapisu z sieci | Hasło użytkownika `cryptobot` i token Bearer do API panelu |

Żadna z tych wartości nie jest zapisana w repozytorium. Sekrety ustawia
operator w środowisku wdrożenia (nigdy w pilikach `.env` trzymanych w repo).
`.env.example` zawiera tylko nazwy, puste pola sekretów i bezpieczne
placeholdery niesekretne.

### Rozdzielenie baz — ważne

`ml/ml_base/db.py` wywołuje `init_schema()` przy każdym `connect()` i tworzy
pełny schemat ML. Dlatego:

- `MARKET_DATA_DATABASE_URL` jest na tym etapie pustą, opcjonalną zmienną.
  Gdy w przyszłości zostanie ustawiona, będzie wskazywać **osobną bazę lub
  schemat** Market Data (np. schemat `market_data`) i nie może być
  współdzielony z ML. Obecny kod jej nie używa.
- `DATABASE_URL` może wskazywać jedynie osobną bazę ML. Domyślnie jest puste,
  czyli ML pozostaje na SQLite — zachowanie zgodne z trybem lokalnym.
- Repozytorium Market Data musi mieć własny, jawny DSN i nie może używać
  `ml/ml_base/db.py:connect()`.

## 3. Wolumeny — blocker wymagający zgody

Obecny `docker-compose.yml` ma historyczne bind mounty:

- `/DATA/AppData/cryptobot/postgres:/var/lib/postgresql/data`,
- `/DATA/AppData/cryptobot/data:/app/data`.

Zostały **zachowane bez zmian**, ponieważ usunięcie lub automatyczna
migracja istniejącej ścieżki danych wymaga osobnej zgody. Oznacza to, że
niniejsza konfiguracja nie jest jeszcze w 100% przenośna na dowolny host.

Propozycja do zatwierdzenia w osobnym kroku (nie wykonana):

1. Zdefiniować top-level `volumes:` z nazwanymi wolumenami, np.
   `cryptobot_postgres_data` i `cryptobot_app_data`.
2. Zrzucić dane z istniejących katalogów hosta i załadować je do nowych
   wolumenów (osobny, zatwierdzony krok migracji).
3. Dopiero po weryfikacji danych zmienić `volumes:` w usługach.
4. Opcjonalnie udostępnić bind mount jako nadpisanie operatora przez
   zmienną środowiskową, bez ścieżek specyficznych dla konkretnego hosta.

Nie wolno wykonać tego kroku bez potwierdzenia, że historyczne dane zostały
zachowane.

## 4. Start (opis — NIE wykonano)

Na docelowym hoście z Docker Engine i Compose v2:

1. Ustaw w środowisku wdrożenia wyłącznie wymagane `POSTGRES_PASSWORD`.
   Opcjonalnie `COMPOSE_PROJECT_NAME`, `POSTGRES_DB`, `POSTGRES_USER`,
   `DATABASE_URL`, `REDIS_URL`, `REDIS_PASSWORD`, `MARKET_DATA_DATABASE_URL`
   (przyszły DSN, nieużywany obecnie) oraz `GUI_BIND_ADDRESS`.
2. Sprawdź statycznie konfigurację:
   `docker compose -f docker-compose.yml config --services`.
3. Dopiero po akceptacji operatora:
   `docker compose up -d --build`.
4. Obserwuj: `docker compose logs -f webui` oraz logi bota w panelu.
5. Domyślnie Docker publikuje panel na `http://127.0.0.1:8765`. Aby udostępnić
   panel w zaufanej sieci lokalnej, ustaw `GUI_BIND_ADDRESS` na adres LAN oraz
   skonfiguruj `GUI_AUTH_TOKEN` do zapisu. Jeśli Docker przekazuje połączenie z
   adresem mostu, token jest potrzebny także do zapisu przez port hosta
   `127.0.0.1:8765`. `GUI_HOST=0.0.0.0` włącza nasłuch wewnątrz kontenera,
   a publikacją portu na hoście steruje `GUI_BIND_ADDRESS`.

Nie dodano klienta Redis do `requirements.txt` w tym etapie — należy do
etapu implementacji Market Data Client. Nie dodano backfillu ani watchlist
workera. `casaos-compose.yml` pozostaje niezmieniony jako alternatywa.

## 5. Backup i restore — runbook (nie wykonano)

### Backup PostgreSQL (format custom)

Z katalogu projektu, z ustawionymi zmiennymi środowiskowymi:

```bash
docker compose exec -T db sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  > "$BACKUP_DIR/cryptobot_pg_$(date +%Y%m%dT%H%M%S).dump"
```

`BACKUP_DIR` wyznacza operator. Backup musi leżeć **poza wolumenem
PostgreSQL** i poza katalogiem danych aplikacji. Retencję, szyfrowanie
i lokalizację ustala operator; repozytorium nie zawiera gotowych dumpów.

### Restore do testowej bazy

Nigdy nie przywracaj bezpośrednio na produkcyjną bazę bez testu:

```bash
docker compose exec -T db sh -c \
  'createdb -U "$POSTGRES_USER" cryptobot_restore_test'
docker compose exec -T db sh -c \
  'pg_restore -U "$POSTGRES_USER" -d cryptobot_restore_test --clean --if-exists --exit-on-error' \
  < "$BACKUP_DIR/cryptobot_pg_YYYYMMDDTHHMMSS.dump"
```

Kontrola integralności po restore:

```bash
docker compose exec -T db sh -c \
  'psql -U "$POSTGRES_USER" -d cryptobot_restore_test \
   -c "SELECT table_schema, count(*) FROM information_schema.tables GROUP BY 1 ORDER BY 1;"'
```

Dodatkowe kontrole liczby wierszy w tabelach Market Data zostaną zdefiniowane
w momencie powstania schematu `market_data` (ten etap nie tworzy schematu).
Weryfikuj też, że `pg_restore` zakończył się kodem 0 i bez błędów w logu.

### Redis

Redis nie jest źródłem danych — **nie wykonuj backupu Redis** jako substytutu
backupu PostgreSQL. Po utracie kontenera Redis dane zostaną odtworzone
z PostgreSQL przez aplikację.

## 6. Rollback konfiguracji Compose

1. Zapisz copy obecnego `docker-compose.yml` i `.env.example` (poza repo).
2. `docker compose down` — bez `-v`; nie usuwa danych ani wolumenów.
3. Przywróć poprzednią wersję plików konfiguracyjnych.
4. `docker compose up -d --build` po zatwierdzeniu przez operatora.
5. Jeśli rollback dotyczy migracji bind mount → named volume, przywróć
   poprzednie `volumes:` i zweryfikuj dane w pierwotnej ścieżce hosta.
6. Nigdy nie używaj `docker compose down -v` bez wyraźnej zgody na utratę
   danych wolumenów.

## 7. Bezpieczeństwo i pozostałe ryzyka

- Hasła nie są literalami w YAML, Dockerfile ani dokumentacji.
- `db` i `redis` nie mają portów na hoście; dostęp mają tylko usługi w sieci
  projektu.
- Redis działa bez AOF i bez RDB (`--save '' --appendonly no`); brak wolumenu.
  Jest usługą przygotowaną, ale nie warunkiem startu bota: `bot.depends_on`
  zawiera tylko `db`, a `webui` zależy wyłącznie od `bot`.
- Model auth Redis: puste `REDIS_PASSWORD` oznacza Redis bez hasła w izolowanej
  sieci projektu; ustawione `REDIS_PASSWORD` uruchamia Redis z `--requirepass`
  i jest używane jako `REDISCLI_AUTH` w healthchecku. Gdy hasło jest ustawione,
  przyszły klient musi uwierzytelnić się tym samym hasłem. Jeśli klient będzie
  używał `REDIS_URL` z hasłem, znaki specjalne muszą być poprawnie zakodowane
  URL — zwykłe wstawienie hasła nie zawsze daje poprawny URL. Zmienna
  `REDIS_PASSWORD` jest przekazywana do `bot` i `webui` wyłącznie jako przyszły
  kontrat konfiguracyjny; obecny kod jej nie odczytuje i nie ma pozornej
  integracji. W razie potrzeby secret-file należy zaprojektować osobno;
  bezpieczna wartość nie została wygenerowana.
- Panel domyślnie wiąże się z hostem na `127.0.0.1` przez `GUI_BIND_ADDRESS`.
  Ustawienie adresu LAN jest świadomą decyzją operatora i nie zastępuje
  uwierzytelniania ani firewalla.
- Nazwa projektu jest domyślnie `cryptobot`; kolizje rozwiązuje operator
  przez `COMPOSE_PROJECT_NAME`.
- Aktywny deployment nie został zidentyfikowany — ten dokument opisuje
  przygotowanie repozytorium, nie stan uruchomiony na serwerze.

## 8. Backup Etap 2D-A (wykonany i zweryfikowany — nie odtwarzano)

- Lokalizacja: `/mnt/storage/cryptobot-backups/pre-migration-20261127-225045/`
- Archiwum: `cryptobot-data.tar.zst` (1 380 583 791 B)
- SHA-256 archiwum: `b2e7759f2b05abd9c204ac7a22d170e74186942349823b00cba4c0097e92caff`
- Manifest: `manifest.txt` (metadane + SHA-256 plików źródłowych)
- Checksum pliku: `cryptobot-data.tar.zst.sha256`
- Źródło: `/DATA/AppData/cryptobot/data` (4 pliki, ~6,28 GB ML SQLite; brak sidecarów)
- Storage docelowy: mergerfs pod `/mnt/storage` (branches `/mnt/disk1`–`/mnt/disk3`), **nie ZFS**.
- Walidacja: `tar -tzf` OK, `zstd -t` OK, brak ścieżek absolutnych/traversal, rozmiary zgodne,
  `PRAGMA integrity_check` = `ok`, SHA-256 źródłowej i wypakowanej bazy zgodne.
- Źródło pozostało nietknięte (rozmiar, mtime, SHA-256 bez zmian).

Nie odtwarzaj backupu ani nie kopiuj danych w tym etapie.

## 9. CRYPTBOT_DB_PATH (zachowanie istniejącej bazy ML)

Docelowy Compose ustawia jawnie w usługach `bot` i `webui`:

```yaml
CRYPTBOT_DB_PATH: /app/data/ml_events.sqlite3
```

zachowując istniejący bind mount `/DATA/AppData/cryptobot/data:/app/data`. Dzięki temu
istniejąca baza ML (~6,28 GB) pozostaje tą samą bazą SQLite; nie następuje kopiowanie
ani migracja do PostgreSQL. `DATABASE_URL` pozostaje puste (legacy ML SQLite), a
`MARKET_DATA_DATABASE_URL` puste/opcjonalne (obecny kod go nie używa).

## 10. Procedura przyszłego przełączenia (kontrolowanego) — NIE WYKONANO

1. Operator potwierdza okno serwisowe.
2. Stary stack pozostaje zatrzymany.
3. Ponownie potwierdzić brak writerów (procesy `dex_bot.py`, otwarte pliki, montaże rw).
4. Zweryfikować backup i jego checksum (ścieżka i SHA-256 z sekcji 8).
5. Dopiero po odrębnej zgodzie operatora uruchomić nowy stack.
6. Zweryfikować, że `CRYPTBOT_DB_PATH` wskazuje `/app/data/ml_events.sqlite3`.
7. Zweryfikować GUI, procesy, logi i dane.
8. Rollback: zatrzymać nowy stack, zabezpieczyć nowe dane, przywrócić poprzedni Compose,
   nie nadpisywać historii bez decyzji operatora.

Stary kontener `cryptobot` musi pozostać zatrzymany podczas przełączenia z powodu:
- zajętego portu 8765;
- współdzielonego bind mountu danych;
- potencjalnego konfliktu/starej sieci projektu `cryptobot_default`.

Nie usuwaj starego kontenera ani sieci w tym etapie. Nie wykonuj deploymentu Dockge.


## 11. PostgreSQL: stary vs nowy katalog (Etap 2D-D)

- `/DATA/AppData/cryptobot/postgres` — stary, nieznany katalog (nlink=19, niepusty). **Pozostawiony bez zmian** — nie czytany, nie modyfikowany, nie montowany.
- `/DATA/AppData/cryptobot/postgres-new` — nowy katalog dedykowany temu stackowi. Tworzony w Etapie C z UID/GID użytkownika `postgres` z obrazu `postgres:16-alpine`. Montowany jako `/var/lib/postgresql/data`.
- Bind mount SQLite `/DATA/AppData/cryptobot/data:/app/data` pozostaje bez zmian.
- `CRYPTBOT_DB_PATH`, `DATABASE_URL`, `MARKET_DATA_DATABASE_URL`, `pid`, komendy, Redis i porty bez zmian.
