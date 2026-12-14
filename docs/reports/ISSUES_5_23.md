# CryptoBot — zmiany dla zgłoszeń #5–#23

Podstawa to main w wersji 712b922. Zestaw zawiera również wcześniejszą łatkę audytową. Należy stosować go samodzielnie na czystej wersji bazowej. Testy wykonano lokalnie. Odczyty rejestru na serwerze były wykonywane bez zapisu.

| Zgłoszenie | Zmiana | Weryfikacja lub ograniczenie |
|---|---|---|
| #5 | Panel zapisuje TRADE_RETENTION_DAYS w trwałej bazie ustawień i sygnalizuje konieczność restartu. | Sprawdzono zapis i ponowne wczytanie 90 w tymczasowej bazie. W aktywnym środowisku jest 0. Nie włączono kasowania CSV ani retencji na serwerze. |
| #6 | Domyślnie najwyżej jedna równoczesna pozycja PAPER na mint. Wygrywa pierwsze dopuszczone ramię w kolejności ARMS. PAPER_SINGLE_PER_MINT=false przywraca tryb porównawczy. | Test dwóch sygnałów i drugiej puli. Stan sprawdzany na podstawie otwartych pozycji silnika, także po ich odtworzeniu. Nie zmieniano historii. |
| #7 | Koszt poślizgu BUY jest już w liczbie tokenów. Do kosztów zakupu dopisywana jest tylko opłata. Przepływ uwzględnia opłatę. | Test dwóch częściowych sprzedaży. Dla schematu v1 podsumowanie i pozycje wyliczają korektę przy odczycie. Surowe wpisy v1 pozostają bez zmian. |
| #8 | Identyfikator wiersza shadow wiąże go z konkretną decyzją, a zamknięcie aktualizuje tylko ten identyfikator decyzji. | Test dwóch zamknięć w odwrotnej kolejności, powtórki i trzeciej próby bez wykonania. |
| #9 | Oddzielone mnożniki bazowe i ML, zapis faktycznej i proponowanej kwoty po ograniczeniach pozycji, gotówki i płynności. | Testy 0,5 i 1,5 oraz ograniczenia kwoty. Model nadal zakłada stały procentowy wynik przy zmianie kwoty. |
| #10 | Dla SELL wartość SOL pochodzi z wyjścia wyceny. Pełne i częściowe wyjście nie zwiększają kosztu otwartych pozycji. | Test różnych ilości tokena i identycznej wartości SOL. Brak dodatniej wyceny wyjścia blokuje symulację. |
| #11 | Silnik rozlicza sygnały kolejno. Sprawdza otwarte pozycje PAPER wszystkich obserwowanych portfeli, a podczas zapisu ponawia kontrolę. | Początkowa symulowana gotówka to limit ekspozycji plus rezerwa. Opłaty i historyczne przepływy pomniejszają dostępne saldo. Nie pobiera salda z portfela LIVE. Istniejące przekroczenie limitów może wstrzymać nowe zakupy. |
| #12 | Kontrola czasu przed wyceną i ponownie po uzyskaniu odpowiedzi. Jedna próba utrwalenia decyzji. | Test z atrapą wyceny. |
| #13 | Rejestrowany jest zastosowany poślizg z limitem 99%, surowa estymacja i oddzielna kara. | Test skrajnego spadku płynności. |
| #14 | Oznaczenia exit, entry, reported_zero i floor, użyta płynność oraz wiek, gdy jest znany. | Wiek bieżącej obserwacji liczony od odebrania danych. Jawne zero dostawcy nie jest zastępowane płynnością wejścia. Stare pomiary bez płynności nie pozwalają rozróżnić braku od zera. |
| #15 | Panel pokazuje przekroczenie czasu i oczekiwanie na cenę. Audyt zapisuje opóźnienie zamknięcia w sekundach. | Test odtworzonego stanu i powrotu wyceny. Bez fikcyjnej sprzedaży. |
| #16 | AI odczytuje nowy werdykt po wygaśnięciu starego. | Test zegara i gotowej odpowiedzi. |
| #17 | Kolejka odfiltrowuje wyciszone wiadomości przed limitem paczki. | Test 20 zwykłych i jednej pilnej wiadomości bez wysyłania powiadomień. |
| #18 | Usunięto przesłanianie importu load_checkpoint. | Odczyt zapisanego punktu kontrolnego. |
| #19 | Zakodowane URI dla ścieżek SQLite w utrzymaniu bazy. | Test ścieżki zawierającej #. |
| #20 | Ponowienie zapisu zachowuje identyfikator i czas, unika podwójnego wpisu oraz nie wydłuża zakończonego okresu oczekiwania. | Test awarii i ponowienia na SQLite. |
| #21 | Zwrot i stan portfela uwzględniają wynik archiwalny. | Test −20 USD przy kapitale 1000 po archiwizacji. |
| #22 | Opcje CLI trafiają do właściwego polecenia, naprawiono import adaptera. | Test --db i BaseAdapter. |
| #23 | Brak danych, puste grupy i zerowe liczebności są obsłużone w narzędziach raportowych. | Test trzech skryptów na małym eksporcie. |

## Kontrola przed wdrożeniem

Wersja zawiera wcześniejsze poprawki obsługi niepełnego stanu etapu LIVE oraz przenośności testów. Nie uruchamiano rzeczywistych zleceń. Przed zmianą retencji trzeba zabezpieczyć także stary plik LIVE CSV. Nie odtwarzano nieznanych ustawień z dawnego pliku .env.

Raport dla #6 i #14 można powtórzyć na kopiach baz. Otwiera oba pliki w trybie tylko do odczytu.

```sh
python tools/paper_audit_report.py --ledger trades.sqlite3 --decisions ml_events.sqlite3 --seconds 5
```

Testy regresji obejmują tests, ml/tests i test_position_sizing.py. Wymagają zależności z requirements.txt oraz ml/requirements-ml.txt i pakietu pytest.

```sh
python -m pytest -q -rs tests ml/tests test_position_sizing.py --import-mode=importlib -o "pythonpath=ml/tests tests"
```
