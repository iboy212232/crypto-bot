# Portfele jako źródło tokenów

W panelu **Portfele** zaimportuj publiczne adresy Solana (TXT, CSV z jedną kolumną lub JSON z listą adresów albo obiektów z polem `address`). Limit to 1000 wpisów na import i 60 kB na plik. Weryfikacja korzysta z `getMultipleAccounts` w partiach do 100 adresów. Zwykłe konta systemowe na krzywej bez danych są włączane. Programy, konta SPL, adresy poza krzywą, inne i nieznane konta pozostają wyłączone. Aby sprawdzić ponownie nierozpoznane konto, usuń je i dodaj ponownie. Ponowny import zachowuje dotychczasowe etykiety i pauzy.

Użyj dedykowanego webhooka Helius raw na endpoint POST /helius z nagłówkiem Authorization równym HELIUS_WEBHOOK_SECRET. Ustaw HELIUS_WEBHOOK_PORT, HELIUS_WEBHOOK_ID i SOLANA_RPC z kluczem Helius. **Synchronizuj z Helius** po potwierdzeniu zastępuje całą listę webhooka aktywnymi adresami, także z poprzedniego modułu. Pusta lista nie jest wysyłana. Po wyłączeniu wszystkich adresów wyłącz webhook u dostawcy, aby nie otrzymywać zbędnego ruchu.

**Ustaw tylko portfele** zapisuje SCAN_SOURCES=wallets. Uruchom bota ponownie w trybie quote. Można też łączyć wallets z innymi źródłami w ustawieniach. Przy wybranym wallets stary mechanizm kopiowania jest nieaktywny, a brak webhooka nie włącza odpytywania. W LIVE skaner portfeli jest wyłączony. Po odznaczeniu wallets i restarcie powróci poprzedni moduł dla starszych wpisów.

## Interpretacja sygnałów

Bot rozpoznaje prawdopodobne zakupy na podstawie podpisu, wywołania obsługiwanego programu (Jupiter v6, Pump, PumpSwap, Raydium AMM/CLMM/CPMM), wzrostu salda tokena oraz wydatku co najmniej 0,005 SOL po odjęciu opłaty albo spadku salda WSOL, USDC lub USDT. Pomija spadki innych tokenów, transakcje nieudane i starsze niż 60 sekund. Złożone operacje mogą dać fałszywy sygnał lub zostać pominięte. Typ konta ani liczba zakupów nie określają rentowności.

Kolejka działa w pamięci, do 1000 mintów. Bot pobiera do 30 mintów co 5 sekund w głównej pętli. Deduplikuje mint przez minutę, wybiera najbardziej płynną parę Solana z odpowiedzi DexScreener i stosuje dotychczasowe filtry. Brak pary przy zapytaniu oznacza pominięcie sygnału. Panel pokazuje ostatnich 50 kandydatów przed filtrami i liczby unikalnych transakcji oraz tokenów z maksymalnie 20 000 obserwacji w ostatniej godzinie od startu procesu. Po restarcie te liczniki zaczynają się od zera.
