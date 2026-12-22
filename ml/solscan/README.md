# Solscan • historia i trening lokalny

Uruchamiaj z katalogu cryptobot-main, w środowisku Python 3.12 z zależnościami projektu. Moduł nie wymaga uruchomienia bota ani dostępu do jego baz. Nie składa zleceń.

```bash
python -m pip install -r requirements.txt -r ml/requirements-ml.txt
python -m ml.solscan --help
```

Ustaw SOLSCAN_API_KEY w środowisku lub lokalnym pliku .env. Nie wklejaj klucza do parametrów programu. Wymagany jest dostęp do właściwych metod Solscan Pro API. W zależności od planu zapytania mogą generować koszty.

## Uruchomienie

Pierwszy przykład pobiera do 20 stron historii wybranego tokena w jednym cyklu. Podstaw publiczny adres mint. Przy dużej liczbie transakcji powtórz polecenie, aby pobrać kolejne strony.

```bash
python -m ml.solscan --token ADRES_MINT --hours 6 --dir ml/data/jeden
python -m ml.solscan --auto --limit 3 --interval 900 --budget 20 --dir ml/data/trendy
python -m ml.solscan --wallets ../axiom-portfele.txt --interval 900 --budget 20 --dir ml/data/axiom
python -m ml.solscan --offline --dir ml/data/axiom
```

- **token** pobiera [swapy tokena](https://pro-api.solscan.io/pro-api-docs/v2.0/refe/v2-token-defi-activities).
- **auto** wybiera tokeny z [rankingu godzinnego](https://pro-api.solscan.io/pro-api-docs/v2.0/refe/v2-token-trending). Historyczne wyniki tej grupy są obciążone doborem tokenów popularnych w chwili pobierania.
- **wallets** czyta TXT z adresami albo JSON Axioma z polem trackedWalletAddress. Do połowy limitu zapytań przeznacza na [historię portfeli](https://pro-api.solscan.io/pro-api-docs/v2.0/refe/v2-account-defi-activities). Wybiera ostatnio kupowane tokeny i pobiera ich historię rynkową. Przy 556 adresach i limicie 20 pierwszy obieg to co najmniej 56 cykli. Lista jest odczytywana na początku każdego cyklu.
- **offline** przelicza raport i model bez dostępu do API.

Bez interval program kończy się po jednym cyklu. Z interval czeka podaną liczbę sekund po każdym cyklu. Ctrl+C zatrzymuje proces. Limit budget dotyczy zapytań w cyklu, nie kosztów całej sesji. Dla interwału 900 s i limitu 20 to do 1920 zapytań na dobę. Brak uprawnień przerywa program. Przy 429, błędzie serwera lub problemach z siecią pętla ponawia pracę w kolejnym cyklu.

## Dane i wyniki

Jeden katalog oznacza jeden eksperyment i jeden proces zapisujący. Użyj nowego katalogu dla innego okresu lub niezależnego modelu. Parametr hours określa początkowe okno dla nowego adresu. Wcześniej dodane tokeny pozostają w rotacji, limit określa liczbę wybieranych kandydatów na cykl. Z czasem rośnie rozmiar bazy i koszt przeliczania. Sprawdzaj postęp czasowy w minutes.csv, szczególnie dla bardzo aktywnych tokenów.

- history.sqlite3 zawiera historię swapów (trades), zakupy wskazujące tokeny (discoveries), zakresy danych (coverage) i postęp (jobs). Pole unfinished obejmuje zadania z niedokończonym oknem. Pobieranie idzie od najstarszej strony, po 100 rekordów. Zakończenie strony i zapis danych następują w jednej transakcji SQLite.
- minutes.csv pokazuje czas końca minuty UTC, medianę cen transakcyjnych, liczbę swapów, unikalne adresy i wolumeny w walucie kwotowanej. Przetwarzane są zewnętrzne trasy swapów względem SOL/WSOL, USDC lub USDT. Inne pary są pomijane. Identyczne swapy w jednej transakcji mogą zostać zliczone jako jeden.
- report.json zawiera stan treningu, parametry modelu i ostatnie oszacowania z czasem obserwacji. Nie są to aktualne kursy. Model wspólny dla rynków uczy się od nowa po cyklu. Wymaga minimum 100 przykładów, 60 treningowych, 20 testowych i obu klas w treningu. Wykorzystuje pięć kolejnych minut i przewiduje, czy mediana ceny pięć minut później będzie wyższa. Brakujące minuty przerywają próbkę. Około 20% najnowszych przykładów służy do oceny, z odstępem chroniącym przed przenikaniem przyszłych wyników do treningu.
- Porównaj brier z baseline_brier. Im niżej, tym lepiej. Punkt odniesienia to stała częstość wzrostów w zbiorze treningowym. Wynik nie uwzględnia poślizgu, opłat ani możliwości wykonania transakcji. Model nie wpływa na PAPER ani LIVE.
