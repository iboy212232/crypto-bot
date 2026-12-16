# Android 0.2.0-beta3 · porównanie 38 makiet

Bazą jest projekt z gałęzi design/cryptobot-v2-mockups, commit e76ff88. Poniżej są odpowiedniki w Compose i zakres implementacji. Nazwy w drugiej kolumnie odpowiadają zrzutom PNG z testów. Wspólne widoki obsługują różne dane. Żaden wynik testowy nie służy do zasilania APK.

| Makieta | Zrzut | Zakres i ograniczenia |
|---|---|---|
| DesignSystem | configuration, appearance | Wspólne kolory, nagłówki, karty, metryki, tryb jasny i ciemny. Systemowe fonty Androida. |
| Home | dashboard | Status, tryb, kapitał PAPER, okres, statystyki, zdarzenia i pauza. SOL na podstawie bieżącego kursu. |
| Scanner | scanner | Radar, czas ostatniego skanu i odliczanie szacunkowe, liczniki, dane tokenów oraz ostatni test usług po jego wykonaniu. |
| ScannerRejected | rejected | Przyczyny z ostatnich 500 decyzji. |
| ScannerWatchlist | watchlist | Lokalne adresy tokenów, alerty o kwalifikacji. |
| TokenDetails | candidate | Lokalny wykres z próbek, zmiany ceny, kontrakt i historia decyzji. Bez uzupełniania brakującej kapitalizacji i pełnego OHLCV. |
| RejectedToken | token | Wspólna karta przyczyny i porównania z bieżącymi progami. |
| RejectedNewt | token | Wiek i obrót 5 min, bez wnioskowania o całej godzinie. |
| RejectedGiga2 | token | Powód silnika, bez liczbowego rozkładu posiadaczy przy braku danych. |
| RejectedRugz | token | Stan weryfikacji i komunikat silnika. Brak ręcznego ponownego RugCheck i pełnego zestawu ośmiu reguł z projektu. |
| Activity | activity | Pozycje, ekspozycja, PnL i poziomy. Zrzut przedstawia stan bez otwartych pozycji. |
| ActivityHistory | history | Filtry i wiersze z wynikiem z ostatnich 300 wpisów. |
| ActivityEvents | events | Skaner, oba tryby, ryzyko i ostrzeżenia systemowe. |
| TransactionDetails | trade | Historia PAPER i powiązane rozliczenie SHADOW wyłącznie przy zgodnym identyfikatorze pozycji. |
| Wallet | wallet | Saldo i operacje PAPER. Oddzielny wykres kosztów SHADOW według strategii. |
| Strategies | strategies | Ranking, wykres kapitału w kolejności transakcji i statystyki oddzielnych portfeli. |
| StrategyDetails | strategy | Rozliczenie, predykcje, obsunięcie, wyniki i koszty za 30 dni. Wyłączanie nowych wejść w ustawieniach strategii. Brak resetu salda z otwartą pozycją. |
| Simulation | simulation | 24h, 7d, 30d lub do 200 ostatnich zamknięć PAPER, wynik bez kosztów jako punkt odniesienia, 10 zapisanych wyników. Brak symulacji na tickach, zmiany prędkości i benchmarku buy-and-hold. |
| Settings | configuration | Kategorie, przejścia i stany usług. |
| TradingConfig | trading, exit | Sizing, limity, TP, SL, trailing, czas, płynność, wiek, minimalna liczba sprzedaży i kupujących, strategie. Brak ręcznej konfiguracji progów udziału holderów i ML z makiety. |
| BotConfig | runtime | Start, stop, restart, interwał, limit per strategia, bateria i godziny wejść. Brak autostartu przy otwarciu aplikacji, limitu na godzinę i automatycznego zamykania pozycji po zatrzymaniu usługi. |
| RiskExecution | risk | Edytowalne limity i koszty SHADOW z resetem edycji, jednostki zgodne z silnikiem. |
| LiveReadiness | readiness | Sześć warunków testowych i dwie zablokowane funkcje rzeczywistego handlu. |
| Connections | connections | Ręczny test zapisanego RPC i publicznych odczytów dla SOL, pomiar czasu i edycja kluczy. Brak testu prywatnych kluczy dostawców i automatycznego przełączania RPC. |
| AIML | model | Trening mnożników, statystyki propozycji i kierunek predykcji SHADOW w ciągu 30 dni. Brak feature importance, tygodniowego harmonogramu treningu i wyboru wersji archiwalnej modelu. |
| DataManagement | diagnostics | Pamięć, import, eksport, stan silnika i logi. Brak czyszczenia cache i kompletnego transferu SHADOW. |
| Logs | logs | Filtry poziomu, daty i źródła, wyszukiwanie, kopiowanie i eksport TXT. Odczyt 64 KiB. |
| Notifications | inbox | Ostatnie 50 alertów, trzy kategorie, oznaczanie przeczytanych i godziny ciszy z wyjątkiem ostrzeżeń. |
| Appearance | appearance | Trzy motywy, waluta głównego salda, kolory, większy tekst, gęstość wpisów i ograniczanie ruchu. |
| Language | language | Polski, angielski oraz wybór według systemu. Część starszych komunikatów, import, logi i wyniki silnika zachowują język źródłowy. |
| About | about | Wersja, pakiet, ABI i kopiowanie diagnostyki. Bez aktualizatora i centrum dokumentów prawnych. |
| Onboarding | setup1–4 | Kreator połączenia, trybu, kapitału, filtrów i tła. |
| Tutorial | tutorial | Lista tematów i trwały postęp. |
| Tour1 | tour1 | Portfel i statystyki. |
| Tour2 | tour2 | Tryby i ich ograniczenia. |
| Tour3 | tour3 | Skaner. |
| Tour4 | tour4 | Obsługa pozycji. |
| Tour5 | tour5 | Pauza i zatrzymanie. |

## Kontrola wersji

- 757 zaliczonych testów Python, 6 pominiętych i 185 zaliczonych podtestów.
- 15 testów JVM, w tym 8 scenariuszy Robolectric. 41 zrzutów wybranych stanów przy 412 × 915 dp, Android API 34. Są to scenariusze z testowym źródłem danych. Testy nie stanowią automatycznego porównania pikseli z HTML.
- Gradle assembleDebug, testDebugUnitTest i lintDebug zakończone. Lint zgłosił 0 błędów i 6 ostrzeżeń dotyczących zależności, zgodności ChromeOS, blokady uśpienia, zapisu preferencji oraz raportowania pojemności dysku.
- Podpis debug zweryfikowany przez apksigner. Pakiet pl.cryptobot.beta.debug, kod wersji 10, arm64-v8a, Android 8+. Sprawdzono moduły silnika w APK i brak testowej FixtureActivity.
- Przed użyciem na urządzeniu pozostają testy uruchomienia Chaquopy, rzeczywistych połączeń, usypiania oraz wznowienia pracy. LIVE pozostaje zablokowany.
