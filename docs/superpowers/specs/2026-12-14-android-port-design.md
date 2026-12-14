# CryptoBot na Androida: projekt

Status: do akceptacji. Gałąź: `android-port`.

## Cel

Samodzielna apka na telefon: bot w środku, start/stop z apki, praca w tle, bez serwera.

- **Cele:** obecny kod bota i API panelu, natywny interfejs, jeden plik APK (instalacja ręczna), dane o twardym limicie, płynne działanie na ARM.
- **Poza zakresem v1:** Google Play, iOS, transakcje LIVE, Postgres, copy trading (później).
- **Najpierw:** wersja testowa, żeby zobaczyć, jak to chodzi na telefonie.
- **Porażka to:** telefon zapchany danymi, system po cichu ubija bota, druga wersja logiki bota do utrzymywania.

## Podejścia

| | Opis | Koszt | Decyzja |
|---|---|---|---|
| A | Natywna apka z Pythonem (Chaquopy) | wheel dla `solders`, start bota bez `subprocess` | **wybrane** |
| B | Termux + apka-przycisk | ręczna instalacja, to nie pełna apka | odrzucone |
| C | Przepisanie w Kotlinie | ~10 tys. linii, dwie wersje logiki | odrzucone |

## Budowa

Katalog `android/` (Kotlin, mały). Kod Pythona jest brany z katalogu głównego repo, bez kopii.

| Część | Zadanie |
|---|---|
| Ekrany | natywne (Kotlin, Jetpack Compose); dane i sterowanie z API `gui/app.py` na `127.0.0.1`, z tokenem |
| Usługa bota | usługa pierwszoplanowa w **osobnym procesie** `:bot`, uruchamia `dex_bot.main()` |
| Powiadomienie | stałe: stan bota i przycisk Stop |

Osobny proces zastępuje dzisiejszy `subprocess`: każdy start to świeży interpreter i świeże ustawienia, a stop to zakończenie procesu. Pliki (SQLite, jsonl, stan) są wspólne, tak jak teraz. W panelu zmienia się tylko sterowanie botem (start, stop, stan, log).

Chaquopy opisuje drugi proces jako możliwy, ale niewspierany wprost. Dlatego to pierwsza rzecz do sprawdzenia. Plan awaryjny: bot jako wątek z flagą stopu i restartem apki po zmianie ustawień.

**Praca w tle:** typ usługi `specialUse` (`dataSync` ma od Androida 15 limit 6 h na dobę), wake lock, prośba o wyłączenie optymalizacji baterii. Część producentów mimo to ubija usługi; apka pokazuje czas ostatniego obiegu pętli, żeby było to widać.

**`solders`:** nie ma wersji na Androida. Najpierw próba kompilacji (maturin + NDK), bo kod podpisywania zostaje bez zmian. Czy Chaquopy przyjmie taki wheel, dokumentacja nie mówi. Plan awaryjny: PyNaCl i własna obsługa transakcji, z testami porównującymi wynik z `solders`.

**Cel sprzętowy:** tylko `arm64-v8a`, `minSdk` 26.

## Interfejs

Natywny, bez `WebView`. Python i jego API (`/api/state`, `/api/trades`, `/api/start`, ustawienia) zostają, więc logika się nie dubluje; od nowa piszemy tylko ekrany, a `gui/index.html` nie trafia do apki.

| Ekran w wersji testowej | Zawartość |
|---|---|
| Start | stan bota, Start/Stop, otwarte pozycje, wynik, ostatni obieg pętli |
| Transakcje: Historia | lista z filtrem, szczegóły transakcji z wykresem |
| Transakcje: Portfel | portfel domyślny: saldo, zawartość, operacje, wykres, dopłata |
| Transakcje: Podgląd | saldo i wykres po adresie publicznym, tylko odczyt, bez klucza |
| Otwarta pozycja | wynik, wykres od wejścia, progi |
| Log | ostatnie linie bota |
| Ustawienia | tryb, najważniejsze parametry, limit danych |
| Pierwsze uruchomienie | kreator: tryb i RPC, kwoty, filtry, zgody na pracę w tle |
| Konfiguracja bota | te same pola później, plus klucze API i doradca AI |

Kreator i konfiguracja zapisują przez istniejące `/api/setup` (ta sama walidacja co w panelu web). Kreator otwiera się, dopóki bot nie jest skonfigurowany; można go uruchomić ponownie z Ustawień.


**Portfel paper jak prawdziwy (tryb papier).** Po wybraniu trybu papier w kreatorze apka sama tworzy portfel i przypisuje go jako domyślny. Wygląda i działa jak portfel w trybie LIVE: nazwa, identyfikator, saldo w SOL z przeliczeniem na USD, posiadane tokeny (otwarte pozycje) i historia operacji (wpłata startowa, dopłaty, kupno, sprzedaż). Transakcje są przypisane do portfela przez tryb: papier do portfela paper, LIVE (później) do prawdziwego, na tych samych ekranach.

- Identyfikator ma postać `PAPER-xxxx`. Nie jest adresem Solany i nie ma przycisku "Odbierz", żeby nikt nie wysłał na niego prawdziwych środków.
- Saldo liczy istniejący `paper_wallet.py` w USD; SOL to przeliczenie po bieżącym kursie.
- Zakładka "Portfel" to portfel domyślny, "Historia" to zamknięte transakcje, "Podgląd" to prawdziwe adresy tylko do odczytu.

Podgląd: historia zbiera się od dodania adresu (migawki co kilka godzin i przy odświeżeniu), liczone do limitu danych. To nowa rzecz w Pythonie, podobnie jak krzywa wartości portfela demo.

Później: skaner, podgląd ML, śledzenie cudzych portfeli, pełna administracja. Cena podejścia: każda nowa funkcja panelu web wymaga osobnego ekranu w apce.

Odrzucone: `WebView` (mało pracy, ale nie to, czego oczekujemy od apki), Flutter (trzeci język obok Kotlina i Pythona).

## Miejsce na telefonie

Limit całości danych: **200 MB** (ustawienie w panelu).

1. **Nie zapisywać tego, czego telefon nie używa:** obserwator odrzuceń, śledzenie cudzych portfeli. Ślady cen tylko dla zamkniętych transakcji (wykres w szczegółach), w ramach retencji. Dane dla ML zostają, z limitem wierszy.
2. **Retencja:** zamknięte transakcje 30 dni (suma PnL zostaje), zdarzenia skanera 48 h (już tak działa), logi i pliki jsonl rotowane po kilka MB.
3. **Strażnik limitu:** co godzinę liczy rozmiar; po przekroczeniu usuwa kolejno logi, dane pomocnicze, najstarsze transakcje, potem zwalnia miejsce w SQLite (`VACUUM`). Otwartych pozycji, stanu i śladu LIVE nie rusza.

Baza z serwera (~6 GB) nie trafia na telefon. Apka zaczyna od pustej.

## Wydajność

Bot głównie czeka na sieć, więc na telefonie liczą się bateria i pamięć.

- Profil "telefon" w ustawieniach: rzadsze ceny otwartych pozycji (`POSITION_TICK_SEC` z 2 s na 10 s), wyłączone zadania z punktu 1.
- Ekrany odświeżają dane tylko, gdy są widoczne.
- Najpierw pomiar na telefonie (procesor, RAM, bateria z godziny pracy), potem dalsze zmiany. Kodu bota nie przerabiamy "pod ARM" na zapas.

## ML

Zostaje, bez przepisywania. Chaquopy ma gotowe biblioteki dla `arm64`:

| | Na telefonie | Dziś wymagane |
|---|---|---|
| Python | 3.10 | 3.12 (Docker) |
| numpy | 1.23.3 (jest też 1.26.2) | >=1.26 |
| pandas | 2.1.3 | >=2.1 |
| scikit-learn | 1.3.2 | >=1.4 |
| scipy | 1.8.1 (wymaga numpy < 1.25) | zależność sklearn |

Sprawdzone na PC (Python 3.10, te wersje): testy ML 542/542. Testy bota 584 przeszły, 4 nie, i te same 4 nie przechodzą na tym PC z obecnymi bibliotekami. Czy wheele Chaquopy zainstalują się razem, pokaże pierwszy build.

- Lżejsza część (`strategy_learner`) to własna regresja na numpy/pandas; sklearn jest tylko w trenowaniu modeli shadow.
- Modele z serwera nie przejdą na telefon (inna wersja sklearn); telefon trenuje własne.
- Trenowanie tylko przy podłączonej ładowarce.
- Jeśli pomiar pokaże, że sklearn jest za ciężki: trenowanie zostaje na PC lub serwerze, a telefon tylko dostaje wagi. Dopiero wtedy.

## Powiadomienia

Zamiast ntfy systemowe powiadomienia Androida. `settings_admin/notify.py` dostaje drugi sposób wysyłki, zdarzenia i ustawienia zostają te same.

## Czego trzeba do zbudowania

| | Stan na tym PC |
|---|---|
| Android Studio z SDK (można na D:, na C: zostało 37 GB) | brak |
| Android NDK, dla `solders` | brak |
| Rust | jest (1.99.1), brakuje celu `aarch64-linux-android` i `maturin` |
| Python 3.10 do budowania | do wskazania (np. z `uv`) |
| JDK | jest 25; do Gradle bezpieczniej użyć tego z Android Studio |
| Telefon | Android 8+, 64-bit ARM, instalacja APK z pliku lub przez USB |

## Bezpieczeństwo

- v1 działa w trybie `quote`: transakcje na papierze, bez klucza portfela na telefonie.
- LIVE to osobny etap: klucz w Android Keystore i blokada przed równoległym botem na serwerze z tym samym portfelem.
- Panel słucha tylko na `127.0.0.1` i wymaga tokenu (inne apki na telefonie widzą ten port).

## Kolejność

1. Narzędzia i szkielet: apka z usługą w tle i ekranem Start, sprawdzenie drugiego procesu, wheela `solders` i bibliotek ML. Wersja testowa na telefon.
2. Ekrany: Start, Transakcje, Log, Ustawienia.
3. Limit danych, profil "telefon", powiadomienia, trenowanie ML.
4. Pomiar na telefonie.

## Sprawdzenie

- Test: po sztucznym zapełnieniu danych strażnik schodzi poniżej limitu i nie rusza otwartych pozycji.
- Na telefonie: bot pracuje noc ze zgaszonym ekranem, bez dziur w pętli.
- Istniejące testy przechodzą; wersja serwerowa działa jak dotąd.

## Zostaje dla wykonawcy

Wersje narzędzi (Chaquopy, Gradle, Python), wygląd powiadomienia i ikona, dokładne progi rotacji. Do zbudowania potrzeba Android SDK, a dla `solders` także NDK i Rust.
