# Sygnały kopiowania z webhooka Helius

Data: 2026-12-14. Status: zaakceptowany i zaimplementowany, niewdrożony.

## Po co

Odpytywanie portfeli kosztuje kredyty także wtedy, gdy nic się nie dzieje, i wraca do
portfela co kilka minut, a zdarzenia starsze niż 60 s są odrzucane. Webhook ma dawać
zdarzenie w kilka sekund i kosztować tylko przy ruchu.

## Cele i nie-cele

Cele: sygnały kopiowania bez odpytywania RPC; ok. 170 tys. kredytów na miesiąc
(szacunek z jednej doby, 16 portfeli, tylko udane transakcje).

Nie-cele: prawdziwe transakcje (kopiowanie zostaje papierowe), automatyczne
zakładanie i aktualizowanie webhooka przez API, zmiany w skanie i filtrach.

Porażką byłoby: wystawienie panelu do internetu albo fałszywe sygnały.

## Rozważane podejścia

| Podejście | Koszt na miesiąc | Uwagi |
|---|---|---|
| **A. Dane z treści webhooka** (wybrane) | ok. 170 tys. | więcej kodu |
| B. Webhook tylko jako sygnał, potem odpytanie RPC | do ok. 850 tys. | mało kodu, prawie bez oszczędności |
| C. Zostaje odpytywanie, rzadziej | zależnie od interwału | gubi jeszcze więcej sygnałów |

## Projekt

### Droga zdarzenia

Helius (`raw`, `txnStatus` = udane) → Tailscale Funnel, port 8443 →
`127.0.0.1:8766` na serwerze → odbiornik w procesie bota → kolejka → wątek kopiowania.

Panel (8765) nie jest wystawiany.

### Odbiornik

- Wątek w procesie bota, `ThreadingHTTPServer`, tylko `POST /helius`.
- Włącza się, gdy ustawione są `HELIUS_WEBHOOK_SECRET` i `HELIUS_WEBHOOK_PORT`.
- Nagłówek `Authorization` porównywany z sekretem przez `hmac.compare_digest`;
  zły lub brak: 401. Treść powyżej 5 MB: 413.
- Odpowiada 200 od razu po wstawieniu do kolejki (Helius czeka 1 s).
  Kolejka ma limit; przy przepełnieniu zdarzenie jest pomijane z ostrzeżeniem w logu.
- Sekretu i treści żądań nie logujemy.

### Przetwarzanie

Treść to tablica transakcji. Dla każdej:

1. Pomiń, gdy `meta.err` nie jest puste (ochrona, gdyby filtr po stronie Helius nie działał).
2. Dla każdego śledzonego adresu zsumuj po mincie `preTokenBalances` i
   `postTokenBalances`, gdzie `owner` to ten adres.
3. Gdy sumy się różnią, zbuduj dwie migawki („przed" i „po") z `blockTime` i
   podpisem transakcji i przekaż do `check_wallet_atomic`, jak przy odpytywaniu.
4. Dalej bez zmian: decyzja i papierowe wykonanie jak w `copy_tick`.

Nie trzeba trzymać stanu portfela ani go odświeżać: oba stany są w transakcji.
Powtórne dostarczenie tego samego zdarzenia daje ten sam identyfikator, więc nie
tworzy drugiego sygnału (do potwierdzenia testem).

### Tryb pracy

Z włączonym webhookiem wątek odpytywania portfeli nie startuje. Usunięcie
`HELIUS_WEBHOOK_SECRET` i odtworzenie kontenera
(`docker compose up -d --no-build --force-recreate webui`) przywraca odpytywanie.
Zmiana sekretu wymaga tego samego. Restart bota nie wystarcza, bo panel przekazuje
botowi własne środowisko.

Migawki z webhooka są częściowe (tylko konta z transakcji), więc dostają
`provider = helius_webhook`, a odpytywanie nie może ich brać jako punktu odniesienia.

### Różnice względem odpytywania

- Brak sygnałów `TRANSFER` z licznika transakcji z 24 h.
- Portfel z kilkoma kontami tego samego tokena: transakcja pokazuje tylko użyte
  konta, więc częściowa sprzedaż może wyglądać jak zamknięcie pozycji.

## Zabezpieczenie po zatrzymaniu

Dziś panel uruchamia bota tylko na swoim starcie (`GUI_AUTOSTART=1`), a po awarii
procesu albo przebudowie kontenera bot może zostać zatrzymany.

**Wznawianie bota (panel).** Panel zapisuje w katalogu danych, czy bot ma działać:
„Start" ustawia tak, „Stop" ustawia nie. Gdy ma działać, a proces się zakończył
(także po restarcie kontenera), panel uruchamia go ponownie po 10 s, 30 s, 60 s,
dalej co 5 min i wysyła powiadomienie ntfy. „Stop" z panelu jest zawsze respektowany.
Bot, który żyje, ale się zawiesił, nie jest restartowany (zostaje obecny watchdog).

**Włączanie webhooka (bot).** Gdy ustawione jest `HELIUS_WEBHOOK_ID`, bot przy
starcie i co godzinę sprawdza webhook przez API Helius, a wyłączony włącza
(`PATCH /v0/webhooks/{id}` z `{"active": true}`, 100 kredytów tylko wtedy).
Klucz API bierze z już ustawionego adresu RPC; klucz nie trafia do logu.
Błąd API to ostrzeżenie w logu, nie zatrzymanie bota. Koszt samego odczytu
webhooka do potwierdzenia przy wdrożeniu.

Zdarzenia z czasu przestoju przepadają.

## Konfiguracja po stronie użytkownika

1. W `/app/data/.env`: `HELIUS_WEBHOOK_SECRET`, `HELIUS_WEBHOOK_PORT=8766`, po założeniu
   webhooka także `HELIUS_WEBHOOK_ID`.
2. W `docker-compose.yml` (na serwerze `compose.yaml`, edytuje użytkownik) usługi `webui`:
   `"127.0.0.1:8766:8766"`.
3. `tailscale funnel --bg --https=8443 http://127.0.0.1:8766`
4. W panelu Helius: webhook typu `raw`, tylko udane transakcje, URL
   `https://host.example.ts.net:8443/helius`, `authHeader` = sekret, 16 adresów.

Zmiana listy portfeli wymaga ręcznej edycji webhooka (100 kredytów).

## Ryzyka

- **Zatrzymany bot:** zdarzenia przepadają i są liczone jako kredyty. Na darmowym
  planie webhook z 95% błędów przez 24 h zostaje wyłączony; bot włącza go po starcie.
- **Pętla awarii:** bot padający od razu po starcie będzie ponawiany co 5 min.
- **Ponawianie:** dokumentacja Helius jest sprzeczna (3 próby albo 24 h). Nie
  polegamy na nim, bo stare zdarzenia i tak odrzuca limit 60 s. Transakcji, której
  przetwarzanie się nie udało, Helius nie dostarczy ponownie: 200 idzie już przy
  zakolejkowaniu.
- **Publiczny adres:** każdy może wysyłać na niego żądania; bez sekretu dostaje 401.
- **Koszt rośnie z ruchem portfeli;** warto sprawdzić licznik po pierwszej dobie.

## Testy

- Parser: kupno, częściowa sprzedaż, zamknięcie, nieudana transakcja, obcy `owner`.
- Odbiornik: zły sekret, zbyt duża treść, poprawne żądanie.
- Powtórka tego samego zdarzenia nie tworzy drugiego sygnału.

- Wznawianie: awaria powoduje restart, „Stop" nie, stan przeżywa restart panelu.
- Webhook: wyłączony zostaje włączony, włączony nie jest edytowany.

## Zostawione wykonawcy

Nazwy funkcji, rozmiar kolejki, podpięcie pod watchdog wątku kopiowania.

Źródło formatu `raw` i limitów: https://www.helius.dev/docs/webhooks (odczyt 2026-12-14).
