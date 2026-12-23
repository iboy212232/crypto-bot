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

## Progi PAPER i zakup początkowy

W strategy-lab.sqlite3 tabela paper_epochs utrzymuje początek path_v2 po restarcie.
W meme-ml.json pole groups.path.variants porównuje symulacje na zapisanych
prognozach po tej dacie, wyłącznie dla kompletnych ścieżek cenowych.
Wszystkie stosują próg stopu poniżej 25%, osobno blokują 300 sekund i używają
10 USD. Zmiana progu dotyczy prawdopodobieństwa +50% przed stopem.
Wyniki są przeliczane po odświeżeniu zbioru. Brak płynności w pomiarach może
wykluczyć ścieżkę z oceny. To ogranicza wiarygodność symulacji.

Tabela dev_launch w lab-wallets.sqlite3 zapisuje initialBuy oraz dostępne solAmount
z komunikatów create. Cechy wymagają wcześniejszego zapisu i znanego twórcy.
Zakup przy premierze i późniejsze przepływy są mierzone oddzielnie.

## Dev Wallet Tracker

Tracker korzysta wyłącznie z publicznego węzła Solany. Dzienny budżet UTC
w dev-tracker.sqlite3 przeżywa restart. Limit 128 MB obejmuje odebrane treści
WebSocket oraz HTTP bez narzutu protokołu. Po przekroczeniu ostatnim komunikatem
następuje pauza. Maksymalnie 32 subskrypcje, 96 prób połączenia, 12 000 komunikatów
sterujących i 300 prób HTTP dziennie. Wyłączenie płatnego failover dotyczy trackera.
HTTP sprawdza wybrane odpływy poza Pump.fun. Strumień nie odtwarza luk.
Rejestrowane są potwierdzone zdarzenia TradeEvent programu Pump.fun, dla tokenów
o 6 miejscach dziesiętnych. Odpływ salda nie uruchamia sprzedaży PAPER.
Obserwacja do 30 minut od startu, rotacja, priorytet nowych prognoz.
Zapis dotyczy portfela twórcy z pump_launches i dodatniego zakupu w dev_launch.

Raport groups.path.variants zachowuje pierwotne progi. Raport dev porównuje
te same wejścia od dev_v1 w paper_epochs na podstawie zapisanych prognoz
i kompletnych ścieżek. Wszystkie warianty rezerwują pełne 300 s, nawet przy
wcześniejszym wyjściu. Przy braku sygnału lub danych obowiązuje wynik bazowy.
Dev Guard reaguje na pierwszą sprzedaż widzianą po wejściu. Dev Guard 25
sumuje sprzedaże po wejściu względem zakupu początkowego. Wyjście następuje
po następnej wycenie. Wcześniejsze ruchy i brak pełnego pokrycia mogą zaniżać sumę.

Dev ML wykorzystuje regresję logistyczną na wcześniejszych zamkniętych oknach.
Raz na token przy pierwszym odczycie ze sprzedażą lub po 60 s od wejścia
przewiduje spadek ceny o co najmniej 15% lub spadek płynności o połowę
w pozostałej części okna. Próg wyjścia 60%. Wymaga 40 przykładów, pięciu
ze sprzedażą oraz minimum pięciu dla każdej klasy. Wynik obliczany po zamknięciu
okna wyłącznie z informacji dostępnych w symulowanej chwili decyzji.
Zbiór obejmuje również odrzucone tokeny. Wynik jest symulacją, a pokrycie
oznacza choćby częściowe przecięcie z oknem subskrypcji.

Audyt wszystkich dostępnych prognoz ścieżki uruchamia się w /app poleceniem `python -B -m tools.audit_meme_forward`. Obejmuje także dane sprzed uruchomienia wariantów i dodatkowy próg 55%.
