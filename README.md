# cryptobot

Bot edukacyjny do memecoinów na Solanie. Skanuje nowe pule, odsiewa podejrzane tokeny i testuje
cztery strategie **na papierze**, a potem raportuje, która faktycznie zarabia.

> **To nie jest maszyna do zarabiania.** Memecoiny potrafią stracić całą wartość w kilka minut,
> a żaden filtr nie chroni kapitału. Domyślny tryb `quote` nie wydaje prawdziwych pieniędzy;
> nowe wejścia LIVE są dodatkowo zablokowane w kodzie.

## Start

Potrzebujesz tylko Dockera z Compose v2. Bez portfela i kluczy API.

```bash
git clone <adres-repozytorium> cryptobot
cd cryptobot
cp .env.example .env      # opcjonalnie: GUI_AUTH_TOKEN i klucze API
docker compose up -d --build
```

Panel: <http://127.0.0.1:8765>. Bot startuje razem z nim, a jego logi są w widoku „Logi”.

```bash
docker compose down       # stop; dane zostają na dysku
```

Dane trafiają do `/DATA/AppData/cryptobot/` (inny układ dysków: sekcja `volumes:`
w `docker-compose.yml`).

## Jak to działa

```text
nowe pule → filtry (płynność, wiek, sprzedaże) → bezpieczeństwo (mint, RugCheck, Jupiter)
          → 4 strategie → wyjście (stop / target / trailing / czas / płynność) → raport i pamięć
```

Do tego panel WWW, powiadomienia ntfy, papierowy copy trading, opcjonalny doradca AI i analityka ML.

## Dokumentacja

Wszystko szczegółowo: **[wiki](docs/wiki/README.md)**

- [Jak działa bot](docs/wiki/jak-dziala.md)
- [Konfiguracja](docs/wiki/konfiguracja.md)
- [Uruchomienie i administracja](docs/wiki/uruchomienie.md)
- [Rozwiązywanie problemów](docs/wiki/problemy.md)
- [LIVE (prawdziwe pieniądze)](docs/wiki/live.md)

## Bezpieczeństwo

- Nie wystawiaj panelu do internetu. Tymczasowo każdy w LAN/Tailscale może nim sterować bez hasła;
  ustaw `GUI_AUTH_TOKEN`, aby to zablokować.
- Nie commituj `.env` ani pliku portfela.
- Wyniki z papieru nie przenoszą się automatycznie na LIVE.

## GMGN w trybie odczytu

W kreatorze WWW lub na Androidzie w sekcji **Klucze API** domyślnie działa
współdzielone demo. Aby użyć własnego dostępu, wpisz **klucz API** z
[GMGN](https://gmgn.ai/ai) i zapisz. Puste pole zachowuje poprzednią wartość.
Przełącznik powrotu do demo usuwa własny klucz z aktywnego pliku.
Kopie zapasowe konfiguracji mogą zawierać wcześniejsze wartości.
Nie wpisuj seeda ani klucza portfela. Używaj zaufanego połączenia z panelem.

W pliku `.env` ustaw `GMGN_API_KEY` lub pozostaw pusty dla demo.
`GMGN_ENABLED=false` wyłącza połączenia z GMGN. Po ręcznej edycji
zrestartuj odpowiedni proces. Kreator `python tools/setup.py` pozwala
też wpisać własny klucz lub znak `-`, aby wrócić do demo.

Wykresy minutowe z adresem tokena korzystają z GMGN i mają zapasowe źródło
GeckoTerminal. Opcjonalne źródło skanera `gmgn` w `SCAN_SOURCES`
pobiera trendy 1h. DexScreener dostarcza metryki par do standardowych filtrów.
Domyślny zestaw źródeł skanu pozostaje bez zmian. Dane GMGN są dostępne
także dla analizy tokenów ML i [pobieracza historii](ml/GECKO_HISTORY.md).
Każda instalacja ma własną konfigurację.


## Mikro AI w WebUI

Otwórz zakładkę **Mikro AI** lub adres `/#micro`. Panel pokazuje wyniki testu
chronologicznego, scenariusze sprzedaży do 60 s, historię portfeli, pary oraz
stan kolejki świec. Model ocenia zachowanie obserwowanego portfela. Nie daje
prognozy zwrotu i nie wysyła zleceń.

Na komputerze analitycznym, z własnym zaufanym modelem i zainstalowanymi
zależnościami ML, przygotuj raport w katalogu ignorowanym przez Git.

```bash
python -m ml.wallet_history ml/data/wallets/history.sqlite3 --train
python -m ml.wallet_pairs
python -m ml.micro_export
```

Eksporter sprawdza każdą predykcję testową. Do WebUI przekaż wyłącznie
`ml/data/wallets/analysis/panel.json` w katalogu `MICRO_AI_DIR`.
Kontener może otrzymać ten katalog i plik SQLite kolektora
(`MICRO_AI_CANDLES`) jako wolumeny tylko do odczytu. Plik JSON zawiera adresy
portfeli. Ogranicz dostęp do panelu. Aktualizacja raportu następuje po ponownym
eksporcie, a licznik świec czyta bazę na bieżąco.

### Trwały panel Mikro AI na serwerze
WebUI korzysta z istniejącego wolumenu /app/data. Umieść eksport w
/DATA/AppData/cryptobot/data/micro/panel.json i pozostaw MICRO_AI_DIR nieustawione.
Przy aktualizacji buduj obraz z main, zachowaj wolumen danych i używaj podstawowego
compose.yaml bez starego overlay.yml. Raport wymienia się niezależnie od obrazu.
Na hoście użytkownik agent uruchamia cryptobot-candles.service przez systemd --user
(z włączonym linger). W ~/cryptobot-candles/gui umieść candle_control.py i micro_ai.py.
Katalog micro należy do agent, UID 10001 ma prawo przejścia i odczytu raportu.
Usługa udostępnia control.sock do statusu i start/stop wyłącznie cryptobot-gecko.
Po zmianie usługi skopiuj pliki i wykonaj systemctl --user daemon-reload oraz
systemctl --user restart cryptobot-candles. WebUI wymaga zaufanej sieci lub autoryzacji.

## Licencja

MITNC-1.1 (MIT + No Capture), zob. [LICENSE](LICENSE).
