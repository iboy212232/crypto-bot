# Historia świeczek dla portfeli

Proces w kontenerze `cryptobot-gecko` czyta zakończony zrzut
`/input/history.sqlite3` bez zapisu. Plik wejściowy musi pozostać niezmienny
podczas pracy. Kolejka i wyniki są w `/data/gecko.sqlite3`.
Na serwerze jest to `/mnt/storage/cryptobot-gecko/data/gecko.sqlite3`.

## Wybór źródła

Każde okno obejmuje co najmniej godzinę przed obserwowanym swapem i trzy
godziny po nim. Sąsiednie okna tego samego tokena mogą być scalone do 1000 minut.
Pierwszeństwo mają pierwsze okna tokenów obecnych w wielu portfelach.

Najpierw pobieracz pyta GMGN o świece minutowe w USD po adresie tokena.
Wartość `gmgn` w kolumnie `pool` oznacza serię tokena, bez wskazania konkretnej
puli. Czasy zapytań do API są w milisekundach, w SQLite w sekundach UTC.
Odstęp między zapytaniami to przynajmniej 3 sekundy. W przypadku braku danych,
wyłączenia GMGN lub dłuższej blokady działa ścieżka zapasowa.

1. Dla nowego tokena DexScreener dostarcza adresy pul Solany. Zostają
   w tabeli `dex_pools`. Istniejące listy z Gecko są nadal używane.
2. Pobieracz pomija pule utworzone po oknie. Preferuje pule obecne już
   podczas pierwszego swapu. Bieżąca płynność pomaga ustalić kolejność
   sprawdzania pul. Nie jest historyczną cechą treningową.
3. GeckoTerminal dostarcza minutowe OHLCV w USD. Jeśli dwie najlepsze
   propozycje DexScreenera nie dają danych lub brak odpowiedniej puli,
   pobieracz sprawdza jeszcze listę Gecko i maksymalnie dwie inne pule.
   Puste odpowiedzi i 404 zapisuje osobno dla okna i puli w `misses`.
4. Stan `data` oznacza przynajmniej jedną poprawną świeczkę z wybranego źródła.
   Możliwe są luki i migracje między pulami. Przed treningiem trzeba potwierdzić
   pokrycie minut wejścia i wyjścia. Nie wolno zastępować braków zerową ceną.

## Limity i diagnostyka

Odstęp Gecko zaczyna się od 40 sekund. Po 429 rośnie o 50% do 180 sekund.
Obowiązuje też osobna pauza od 90 sekund do godziny przy kolejnych błędach,
wydłużana zgodnie z Retry-After. Udane odpowiedzi skracają odstęp stopniowo
do 30 sekund. DexScreener ma własny limit. Stan limitów jest w SQLite.
Liczniki w `requests` obejmują okres od wdrożenia hybrydy.

```sql
SELECT kind, status, n FROM requests ORDER BY kind, status;
SELECT provider, datetime(ready,'unixepoch') AS next_utc, delay, failures FROM limits;
SELECT state, count(*), sum(bars) FROM jobs GROUP BY state;
SELECT count(*) AS unique_candles FROM candles;
```

Dla kontroli użyj `docker logs --tail 20 cryptobot-gecko`.
Po zakończeniu proces usypia. Kolejkę obsługuje jeden proces na bazę.

## Konfiguracja pobieracza

Kontener historii nie widzi sekretów bota. Domyślnie używa publicznego demo.
Własny klucz podaj w środowisku kontenera jako `GMGN_API_KEY`, np. przez
osobny `--env-file` z uprawnieniami 600. Zmienna `GMGN_ENABLED=false`
pozostawia tylko ścieżkę DexScreener i Gecko. Nie przekazuj całego pliku bota.
Przy uruchamianiu w repozytorium poleceniem `python -m ml.gecko_history`
moduł czyta także konfigurację projektu przez envfile.

Kontener uruchamia archiwum Python pod dotychczasową ścieżką `/job.py`.
Aby odtworzyć archiwum z katalogu projektu, wykonaj poniższą komendę.

```bash
python3 - <<'PYTHON'
import zipfile
with zipfile.ZipFile("ml/data/gmgn_worker.pyz", "w") as archive:
    archive.write("gmgn.py")
    archive.write("ml/gecko_history.py", "__main__.py")
PYTHON
```

WebUI → Mikro AI → Pobieranie świec zapisuje wybór w /data/candle-source
przez usługę cryptobot-candles. Domyślnie auto (GMGN, potem Dex + Gecko).
Tryb gmgn czeka na limit GMGN bez przełączenia, hybrid szuka pul przez
DexScreener i GeckoTerminal, gecko korzysta tylko z GeckoTerminal.
Zmiana od następnego okna, bez ponownego pobierania zakończonych zadań.
W archiwum pobieracza /job.py plik __main__.py odpowiada ml/gecko_history.py.
