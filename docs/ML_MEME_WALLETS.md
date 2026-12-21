# Portfele w Laboratorium strategii

Moduł działa w procesie PAPER w trybie `quote`. Nie wystawia zleceń ani nie włącza copy tradingu. Oprócz raportów pobieranych przez bota Lab prowadzi [ograniczone próbkowanie udziałów](ML_TURNIEJ.md#portfele).

## Czas i źródła

- `pump_launches` dostarcza adres twórcy i czas wykrycia startu. Model widzi liczbę jego wcześniejszych startów, liczbę w poprzedniej dobie i odstęp od ostatniego startu. Dane z `token_intel` mogą rozpoznać twórcę dopiero po zapisaniu raportu. Bieżące adresy nie trafiają do wektora cech.
- `copy_signals` dostarcza zmiany salda z ostatnich 300 sekund. Wymagane są jakość OK i dwa czasy wcześniejsze od decyzji, czyli czas obserwacji i czas sygnału. Duża zmiana oznacza co najmniej 1000 USD po przeliczeniu liczby tokenów po cenie z decyzji. Zmiany twórcy są liczone osobno. Transfer może zmienić saldo bez kupna lub sprzedaży.
- `lab_ownership` przechowuje agregaty udziałów z raportu znanego w momencie decyzji PAPER. Zmiany w punktach procentowych dotyczą właścicieli widocznych w obu raportach, oddalonych najwyżej o dwie godziny. Dla dużego właściciela wymagamy 1% w poprzednim raporcie. Cache raportu działa godzinę. Po restarcie pierwsza obserwacja rozpoczyna nową parę pomiarów. Lista posiadaczy może obejmować konta techniczne.
- Brak danych nie jest potwierdzeniem braku aktywności. Archiwum swapów bez czasu pobrania jest wyłączone z testu. Dane o saldach mogą być nieaktualne. Panel pokazuje ostatnią obserwację w całej bazie i pokrycie osobno dla każdego okna.

## Ocena

Modele dla 15–70 sekund, ścieżki do 5 minut i 22–35 minut liczą po jednym przykładzie na token w każdym oknie. Porównanie historyczne trenuje dwie wersje na tym samym podziale chronologicznym. Wersja bazowa pomija wszystkie cechy z prefiksem `w_`. Używamy tylko wyników znanych przed początkiem części testowej. Wyniki na nowych danych są odrębne od testu historycznego.

Nowe prognozy zapisują się w `meme_wallet_predictions` w `strategy-lab.sqlite3`. Poprzednie pozostają w `meme_predictions`. Panel korzysta z raportu `/api/strategy-lab`. Statystyki dotyczą wyłącznie przypadków z dostępną ceną. Niskie pokrycie i niewielka próba ograniczają porównywalność wyników.
