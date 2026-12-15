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

Wejście to dwie wyceny Jupiter bez klucza. Wymagany zwrot po modelowanych
kosztach wynosi co najmniej 92%, a wpływ na cenę wejścia najwyżej 10%.
Domyślne wartości to 0,005 SOL na zakup, 0,02 rezerwy, 30 punktów bazowych
poślizgu i 0,00001 SOL kosztu sieci na stronę. Nie odejmujemy ponownie
prowizji tras zawartych w wycenie. To przybliżenie bez faktycznego wykonania,
rent za konta tokenów, potwierdzeń, błędów podpisu i gwarancji płynności.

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
