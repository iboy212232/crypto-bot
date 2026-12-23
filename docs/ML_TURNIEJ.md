# Turniej PAPER

Panel w zakładce Lab pokazuje dwa osobne zestawienia. „Od wdrożenia” zawiera prognozy zapisane po rozpoczęciu turnieju i przed zamknięciem pozycji. „Historia” symuluje ostatnią część okresu z próbkami cen. Reguły powstały po obejrzeniu wyników starszych transakcji, więc powtórka historyczna służy do sprawdzania działania. Ocena skuteczności wymaga późniejszych obserwacji.

## Wspólne zasady testu

Każdy z pięciu wariantów stawia 10 USD na każdą okazję spełniającą jego regułę, bez limitu kapitału i liczby pozycji. Przy limicie 100 USD modele szybko traciły środki i przestawały grać, więc wyniki nie dawały się porównać. Wszystkie korzystają z tych samych wejść PAPER i cen odniesienia. O kolejności decyduje średni wynik na wejście. Zakres 95% uwzględnia powtórzenia tokena i pojawia się od 30 różnych tokenów. Bez niego model pozostaje poza klasyfikacją. Opłata na stronę wynosi 0,5%, poślizg to 1% plus dwukrotność wartości pozycji podzielona przez płynność. Załamanie płynności zmniejsza wypłatę o połowę. Wyniki są wyrażone w USD. Obsunięcie liczymy po realizacji. Wynik obejmuje tylko rozliczone okazje.

| Wariant | Reguła |
|---|---|
| A Bot | Wszystkie wejścia, bazowe wyjście bota ze wspólnymi kosztami |
| B Defender | Szansa dodatniego wyniku co najmniej 10% |
| C Sniper | Co najmniej 25% szans na wzrost o 50% przed stopem w 5 minut |
| D Exit | Wcześniejszy cel 20% albo 45%, stop 6% albo 10%, trailing od 15%, wykonanie na kolejnym odczycie lub przy wyjściu bota |
| E Hybrid | B i C, dodatnia prognozowana wartość netto, ryzyko straty 30% poniżej 25%, bez flagi nietypowych zakupów, wyjście D |

Wykrywanie szybkiego wzrostu korzysta z osobnych etykiet ścieżki ceny z Lab. Pierwsze 15 sekund oraz niekompletne ścieżki nie stanowią dowodu trafienia. Model wyjścia może skracać pozycje tylko wtedy, gdy są dostępne odczyty cen. Bez wcześniejszego wykonania obowiązuje wyjście bazowe.

## Trening

Dane z ostatnich siedmiu dni są ważone według wieku i liczby powtórzeń tokena. Wagi maleją o połowę co dwie doby. Strategia otrzymuje osobny model od 100 próbek, 30 różnych tokenów i 10 wygranych. Pozostałe używają wspólnego. Wyjściami są szansa na zysk, ryzyko straty co najmniej 30% i średnie dodatnie oraz ujemne składowe wyniku. Na potrzeby uczenia obcinamy wyniki do przedziału od −100% do +100%. W rozliczeniu pozostaje pełen wynik symulacji.

Sygnały rynku pochodzą z wcześniejszych zamknięć PAPER w ostatniej godzinie, minimum pięciu. Nietypowa aktywność wymaga co najmniej pięciu zakupów na kupującego oraz obrotu przekraczającego lub równego dwukrotnej płynności albo udziału zakupów od 90%. Wskaźnik nie rozstrzyga o manipulacji.

## Prognozy z RugCheck i GMGN

Tabela „ML · wynik transakcji PAPER” porównuje trzy modele na tych samych wejściach: bazowy, testowy oraz testowy z cechami RugCheck i GMGN. RugCheck daje ocenę ryzyka, zablokowany LP, uprawnienia mint i freeze, launchpad, liczbę wcześniejszych startów twórcy i nazwy ryzyk. GMGN daje liczbę smart money i KOL, rug ratio i bundler rate. Wartości pochodzą z zapisu przy wejściu, a brak danych pozostaje nieznany. Panel podaje, ile zamkniętych transakcji ma te dane. Nowe cechy nie trafiają do turnieju ani do decyzji bota.

## Portfele

W trybie discovery surowe zdarzenia Helius dają dodatkowo zmiany sald w oddzielnej bazie Lab. Klucz sygnatura, mint i właściciel zapobiega powtórzeniom. Funkcja nie uruchamia copy tradingu. Jeśli webhook milczy, stan w panelu pokazuje brak zmian. Niezależnie działa ograniczone próbkowanie publicznych raportów RugCheck, do jednego zapytania co 30 sekund z przerwą po błędach. Porównujemy obserwowane udziały tych samych posiadaczy z wyłączeniem rozpoznanych kont płynności. Raport może pochodzić z cache. Zmiana udziału nie dowodzi sprzedaży.

Dane trafiają do lab-wallets.sqlite3 i są dołączane tylko dla odczytów sprzed wejścia, nie starszych niż pięć minut. Adresy służą do powiązania zdarzeń i nie są publikowane w raporcie. Wartości sprzed wdrożenia bez przypisanego czasu dostępności pozostają wykluczone. Turniej zapisuje prognozy w tabeli forecasts_v1 w strategy-lab.sqlite3.

## Transakcje

Zakładka „Transakcje” rozkłada wszystkie zamknięte transakcje PAPER z `trades.sqlite3` na powód wyjścia, czas trzymania, pierwszą cenę po wejściu, płynność i udział pozycji w płynności. Osobno pokazuje okres od startu testu i wcześniejszy. Raport `lab_trades.py` liczy się co 5 minut, tylko czyta dane i nie zmienia decyzji bota. Filtry „Płynność ≥ 20 tys. USD” i „Pozycja < 1% płynności” wybrano po obejrzeniu wyników do 23.12.2026, więc ich ocena wymaga późniejszych wejść.
