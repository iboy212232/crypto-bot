# Android 0.2.0-beta2 · pokrycie projektu

Porównanie z plikami w `design/cryptobot-v2` z commitu `e76ff88`. Bazą UI jest `d37e4d5`, a bazą silnika scalenie `11e52d0`. Sprawdzono implementację w kodzie i kompilację. Wszystkie widoki wymagają jeszcze porównania na urządzeniu. Warianty odrzucenia korzystają ze wspólnego ekranu. Nie wstawiono przykładowych wyników z makiet do aplikacji.

| # | Makieta | Dostęp i zakres beta2 | Otwarte punkty |
|---|---|---|---|
| 1 | DesignSystem | Theme, Panel, Segments, paleta jasna i ciemna | Typografia i odstępy na urządzeniu |
| 2 | Home | Start, saldo PAPER, historia wartości, wynik, skuteczność, zdarzenia, stop i pauza | Brak globalnej waluty SOL i sterowania LIVE |
| 3 | Scanner | Skaner, sześć liczników z ostatniego cyklu, kandydaci | Brak radaru i zbiorczej kondycji API. Czas kolejnego skanu jest szacowany |
| 4 | ScannerRejected | Odrzucone, najczęstsze przyczyny, osobne tokeny | Zestawienie ostatnich 500 decyzji zamiast statystyki całego dnia |
| 5 | ScannerWatchlist | Obserwowane, zapis na telefonie i alerty o kwalifikacji | Wspólny przełącznik alertów |
| 6 | TokenDetails | Szczegóły decyzji, cena, płynność, wolumen, adres, Solscan, DexScreener i pięć interwałów świec | Świece z lokalnych próbek, bez pełnego OHLCV i kapitalizacji |
| 7 | RejectedToken | Szczegóły odrzucenia z powodem zapisanym przez silnik | Brak kompletnej listy 8 testów |
| 8 | RejectedGiga2 | Ten sam ekran | Brak pełnego rozkładu posiadaczy i punktacji |
| 9 | RejectedNewt | Ten sam ekran, wiek i obrót 5m | Brak obrotu godzinnego |
| 10 | RejectedRugz | Ten sam ekran, stan weryfikacji | Brak szczegółów każdego uprawnienia mint/freeze |
| 11 | Activity | Aktywność, pozycje PAPER, ekspozycja, PnL i pasek SL/TP | Sprawdzić małe ekrany oraz brak wyceny |
| 12 | ActivityHistory | Historia, okres, wygrane i straty, strategia | Do 300 najnowszych wpisów |
| 13 | ActivityEvents | Zdarzenia skanera, PAPER i SHADOW | Brak odrębnych kategorii systemu i ryzyka |
| 14 | TransactionDetails | Wykres PAPER, poziomy i powód wyjścia. Koszty i porównanie predykcji z wynikiem pod strategią SHADOW | Brak wspólnej osi czasu obu symulacji |
| 15 | Wallet | Saldo, wynik zamknięć, otwarte pozycje, wykres, dopłata i adresy | Koszty w strategiach, brak diagramu kosztów |
| 16 | Strategies | Portfel → Strategie, osobne konta, ranking i krzywe | Oś transakcji zamiast wspólnej osi kalendarzowej |
| 17 | StrategyDetails | Szczegóły strategii, pozycja, blokada, ML, koszty, zamknięcia | Brak pełnych statystyk historycznego obsunięcia |
| 18 | Simulation | Replay lokalnych zamknięć PAPER, kwoty SOL, koszt, wynik, spadek, krzywa i pominięcia | 200 ostatnich zamknięć przed filtrem strategii, bez benchmarku, prędkości i wyboru okresu |
| 19 | Settings | Ustawienia handlu, bota, API, ML, danych i pomocy | Część opcji połączona w sekcje |
| 20 | BotConfig | Interwał, limit pozycji na strategię, praca w tle, restart po zapisie | Brak limitu na godzinę i opcji startu razem z aplikacją |
| 21 | TradingConfig | Konfiguracja bota, kwota, ekspozycja, zakres wieku i płynność | Brak edytora reguł wyjścia i progów ML |
| 22 | RiskExecution | Ryzyko i wykonanie, 15 pól SHADOW, kontrola wersji ustawień | Zweryfikować długi formularz z klawiaturą ekranową |
| 23 | LiveReadiness | Dotknięcie trybu, PAPER, SHADOW, pauza, kontrola warunków na strategię | LIVE celowo zablokowany, brak podpisywania |
| 24 | Connections | Test RPC i ustawienia kluczy API | Brak równoczesnego pomiaru opóźnień wszystkich dostawców |
| 25 | AIML | Doradca AI, model ML, trening, walidacja i mnożniki | Brak przebiegu accuracy i feature importance |
| 26 | DataManagement | Eksport, podgląd importu, przywracanie danych, diagnostyka | Brak przycisku czyszczenia cache i pełnego transferu SHADOW |
| 27 | Logs | Logi z godziną, poziomem i modułem, liczniki, filtry daty i źródła, wyszukiwanie, kopiowanie i eksport TXT | Widok obejmuje ostatnie 64 KiB, bez gwarancji siedmiu dni. Starsze wpisy mają moduł ustalany z prefiksu |
| 28 | Notifications | Aplikacja, lokalne kanały transakcji, ostrzeżeń i obserwowanych tokenów | Brak skrzynki i godzin ciszy |
| 29 | Appearance | Aplikacja, motyw ciemny, jasny i systemowy | Brak wyboru waluty i kolorów wykresów |
| 30 | Language | Interfejs po polsku | Brak przełączania PL/EN/System |
| 31 | About | Aplikacja, wersja, stan silnika i diagnostyka | Brak centrum licencji i dokumentów |
| 32 | Onboarding | Cztery kroki, tryb, połączenie, portfel, filtry i praca w tle | Zweryfikować czystą instalację |
| 33 | Tutorial | Samouczek z listą tematów i uruchamianiem od wskazanego kroku | Brak postępu dla poszczególnych tematów |
| 34 | Tour1 | Start i kapitał | Test położenia nakładki |
| 35 | Tour2 | Tryb handlu | Test położenia nakładki |
| 36 | Tour3 | Skaner | Test położenia nakładki |
| 37 | Tour4 | Pozycje i wyjścia | Test położenia nakładki |
| 38 | Tour5 | Pauza i zatrzymanie | Test położenia nakładki |

## Weryfikacja

- `python -m pytest -q tests ml/tests/test_copy_stage2.py` — 751 zaliczonych, 6 pominiętych, 185 zaliczonych podtestów.
- `gradle :app:testDebugUnitTest :app:assembleDebug :app:lintDebug` — 7 testów Kotlin, kompilacja zakończona, 0 błędów i 5 ostrzeżeń. Ostrzeżenia dotyczą dwóch wersji zależności, obsługi ChromeOS x86_64, synchronicznego zapisu preferencji przed restartem i blokady uśpienia bez limitu czasu.
- Aplikacja testowa ma osobny pakiet `pl.cryptobot.beta.debug`. Wymaga Androida od API 26 i arm64-v8a. Nie przejmuje ustawień ani historii poprzedniej instalacji.

## Do sprawdzenia na urządzeniu

1. Czysty start, zgoda na powiadomienia i odmowa, konfiguracja bez kluczy, ponowny start.
2. Przewodnik, przejścia wstecz, obrót i mała szerokość ekranu, trzy motywy.
3. PAPER, cykl skanowania, decyzje i dodanie tokena. Sprawdzić powrót z przeglądarki.
4. SHADOW, zmiana limitu, odrzucenie błędnego zapisu, pauza w trakcie otwartej pozycji, wznowienie. Zweryfikować rozliczenie ATA i opłat.
5. Replay bez historii i po zamknięciach, brak zmiany salda obu symulacji.
6. Zablokowany ekran, utrata sieci i ponowne połączenie, restart usługi, zachowanie danych i zużycie baterii.
