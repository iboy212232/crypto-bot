# Turniej PAPER

Panel w zakładce Lab pokazuje dwa osobne zestawienia. „Od wdrożenia” zawiera prognozy zapisane po rozpoczęciu turnieju i przed zamknięciem pozycji. „Historia” symuluje ostatnią część okresu z próbkami cen. Reguły powstały po obejrzeniu wyników starszych transakcji, więc powtórka historyczna służy do sprawdzania działania. Ocena skuteczności wymaga późniejszych obserwacji.

## Wspólny portfel testowy

Każdy z pięciu wariantów ma własne 100 USD, stawkę 10 USD i do trzech otwartych pozycji. Wszystkie korzystają z tych samych wejść PAPER i cen odniesienia. Zamknięcia zwalniają środki przed kolejnym wejściem. Opłata na stronę wynosi 0,5%, poślizg to 1% plus dwukrotność wartości pozycji podzielona przez płynność. Załamanie płynności zmniejsza wypłatę o połowę. Wyniki są wyrażone w USD. Obsunięcie liczymy po realizacji. Saldo obejmuje tylko rozliczone okazje, więc otwarta pozycja może po zamknięciu zmienić historię symulowanych limitów.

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

## Portfele

W trybie discovery surowe zdarzenia Helius dają dodatkowo zmiany sald w oddzielnej bazie Lab. Klucz sygnatura, mint i właściciel zapobiega powtórzeniom. Funkcja nie uruchamia copy tradingu. Jeśli webhook milczy, stan w panelu pokazuje brak zmian. Niezależnie działa ograniczone próbkowanie publicznych raportów RugCheck, do jednego zapytania co 30 sekund z przerwą po błędach. Porównujemy obserwowane udziały tych samych posiadaczy z wyłączeniem rozpoznanych kont płynności. Raport może pochodzić z cache. Zmiana udziału nie dowodzi sprzedaży.

Dane trafiają do lab-wallets.sqlite3 i są dołączane tylko dla odczytów sprzed wejścia, nie starszych niż pięć minut. Adresy służą do powiązania zdarzeń i nie są publikowane w raporcie. Wartości sprzed wdrożenia bez przypisanego czasu dostępności pozostają wykluczone. Turniej zapisuje prognozy w tabeli forecasts_v1 w strategy-lab.sqlite3.
