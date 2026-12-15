# SHADOW LIVE w panelu

Tryb korzysta ze zdarzeń otwarcia pozycji PAPER. Proces dex_bot.py prowadzi
osobny portfel po 0,1 wirtualnego SOL na strategię. Zamknięcie karty nie
przerywa pracy. Portfele wymagają działającego bota w trybie quote i
SHADOW_ENABLED=true. Nowa baza uruchamia symulację domyślnie. Plik
shadow_wallet.sqlite3 leży obok DEX_STATE_FILE i wymaga trwałego wolumenu.

## Sterowanie

- W zakładce Shadow wybierz PAPER lub pauzę, żeby zatrzymać kolejne wejścia
  symulowane. Otwarte pozycje są nadal monitorowane. SHADOW LIVE wznawia
  przyjmowanie nowych sygnałów. Zwykłe transakcje PAPER i wcześniejszy
  dziennik dex_shadow.jsonl działają niezależnie.
- Zapis limitów modyfikuje wyłącznie portfele SHADOW. Każdy ma jedną
  pozycję. Limity dzienne sumują straty brutto według lokalnej daty serwera.
  Limit łączny i spadek od szczytu dotyczą salda po zamknięciu.
- LIVE otwiera kreator lub podgląd. Brama L3 pozostaje zamknięta. Przycisk
  awaryjny w uwierzytelnionym trybie LIVE tworzy live_buys.stop obok pliku
  stanu. Blokuje nowe zakupy SOL przez Jupiter, pozostawia sprzedaże
  i nie cofa już wysłanych zleceń. Po kontroli stanu operator może ręcznie
  usunąć ten znacznik na hoście. Panel nie umożliwia jego zdjęcia.
- W Ustawieniach ntfy można osobno wyciszyć zdarzenia SHADOW dotyczące
  transakcji oraz problemów. Przerwa w wycenach wyjścia generuje alarm
  po trzecim niepowodzeniu. Wysyłka zależy od konfiguracji ntfy.

## Interpretacja

Przy wejściu pobieramy dwie wyceny Jupiter bez klucza. Limit kosztów wynosi
domyślnie 500 pb (5% kwoty zakupu), maksymalnie 800 pb. Porównujemy z nim
większą z dwóch kwot — stratę przy natychmiastowym wyjściu i sumę kosztów
modelu. Obowiązuje też limit wpływu zakupu na cenę 10%. Domyślny zakup to
0,005 SOL przy rezerwie 0,02 SOL. Stare pozycje zachowują poprzedni model.

### Rozliczenie

- Brutto szacujemy po kosztach trasy zawartych w wycenie. Wycena sprzedaży
  dotyczy kupionej ilości po poślizgu. Do obliczenia brutto skalujemy ją
  liniowo do ilości przed poślizgiem. To przybliżenie przy zmiennej płynności.
  Stawki feeBps mają charakter informacyjny. Nie odejmujemy ich drugi raz.
- Netto = brutto minus poślizg z obu stron (domyślnie po 30 pb),
  opłaty sieciowe, modelowane zamknięcie ATA, ewentualne tipy i nieudane próby.
  Opóźnienie (1500 ms) wpływa na cenę, bez dodatkowego potrącenia. Po
  sygnale wyjścia pobieramy nową wycenę. Przy błędzie zachowujemy powód
  sprzedaży i ponawiamy wycenę w kolejnej rundzie.
- Dodatnie opłaty podpisu i priorytetu pobieramy z wyceny. Bez nich
  przyjmujemy jeden podpis za 5000 lamportów oraz priorytet z 75. percentyla
  próby getRecentPrioritizationFees za ostatnie sloty, bez filtra kont.
  Szacunek to stawka w mikrolamportach pomnożona przez budżet 250 000 CU,
  podzielona przez milion i zaokrąglona w górę. Próba jest ważna 30 s.
  Przy awarii RPC wracamy do 0,00001 SOL na stronę (co najmniej koszt podpisu).
- Domyślnie zakładamy nowe konto tokena, pełną sprzedaż i osobne zamknięcie
  za 5000 lamportów. Depozyt z wyceny lub getMinimumBalanceForRentExemption
  dla standardowego konta 165 bajtów zmniejsza wolne środki do zamknięcia.
  Brak danych blokuje wejście. Rozszerzenia Token-2022 mogą wymagać innej
  kwoty. Wybór ATA=0 symuluje posiadanie konta przed zakupem.
- Jito tip i liczba nieudanych prób są domyślnie zerowe. Próba kosztuje
  tyle co podpis i priorytet sprzedaży. Są to scenariusze do testów,
  bez wysyłania transakcji i potwierdzeń sieci.

Proces sprawdza każdą otwartą pozycję po około 10 s od ostatniej rundy,
zależnie od limitów i opóźnień API. Wyjście uwzględnia TP, SL, trailing
od dodatniego szczytu, limit straty pozycji i czas strategii. Brak wyceny
pozostawia pozycję otwartą z ostatnim kursem. Po restarcie proces wznawia
monitorowanie. Nie odtwarza pominiętych sygnałów ani cen z czasu przestoju.

Raport pokazuje czas aktywnej symulacji na podstawie sygnałów procesu.
Przerwy dłuższe niż minuta nie są doliczane. Wyniki to łączna historia
portfela, również po zmianach limitów. Cele 168 h i 100 zamknięć na
strategię służą do ręcznego przeglądu. ML mierzy trafność znaku i średni
błąd prognozy w punktach procentowych tylko dla pozycji z prognozą.
Ocena dotyczy sygnałów dopuszczonych przez PAPER. Nie uruchamia LIVE.
