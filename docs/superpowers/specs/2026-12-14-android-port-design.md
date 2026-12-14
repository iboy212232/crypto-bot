# CryptoBot na Androida: projekt

Status: do akceptacji. Gałąź: `android-port`.

## Cel

Samodzielna apka na telefon: bot w środku, start/stop z apki, praca w tle, bez serwera.

- **Cele:** obecny kod bota i panelu, jeden plik APK (instalacja ręczna), dane o twardym limicie, płynne działanie na ARM.
- **Poza zakresem v1:** Google Play, iOS, transakcje LIVE, trenowanie ML, Postgres, ntfy, copy trading.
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
| Ekran | `WebView` na lokalny panel (`gui/app.py`, `127.0.0.1`, z tokenem) |
| Usługa bota | usługa pierwszoplanowa w **osobnym procesie** `:bot`, uruchamia `dex_bot.main()` |
| Powiadomienie | stałe: stan bota i przycisk Stop |

Osobny proces zastępuje dzisiejszy `subprocess`: każdy start to świeży interpreter i świeże ustawienia, a stop to zakończenie procesu. Pliki (SQLite, jsonl, stan) są wspólne, tak jak teraz. W panelu zmienia się tylko sterowanie botem (start, stop, stan, log).

Chaquopy opisuje drugi proces jako możliwy, ale niewspierany wprost. Dlatego to pierwsza rzecz do sprawdzenia. Plan awaryjny: bot jako wątek z flagą stopu i restartem apki po zmianie ustawień.

**Praca w tle:** typ usługi `specialUse` (`dataSync` ma od Androida 15 limit 6 h na dobę), wake lock, prośba o wyłączenie optymalizacji baterii. Część producentów mimo to ubija usługi; apka pokazuje czas ostatniego obiegu pętli, żeby było to widać.

**`solders`:** nie ma wersji na Androida. Najpierw próba kompilacji (maturin + NDK), bo kod podpisywania zostaje bez zmian. Czy Chaquopy przyjmie taki wheel, dokumentacja nie mówi. Plan awaryjny: PyNaCl i własna obsługa transakcji, z testami porównującymi wynik z `solders`.

**Cel sprzętowy:** tylko `arm64-v8a`, `minSdk` 26.

## Miejsce na telefonie

Limit całości danych: **200 MB** (ustawienie w panelu).

1. **Nie zapisywać tego, czego telefon nie używa:** obserwator odrzuceń, zbieranie danych dla ML, śledzenie portfeli, ślady cen.
2. **Retencja:** zamknięte transakcje 30 dni (suma PnL zostaje), zdarzenia skanera 48 h (już tak działa), logi i pliki jsonl rotowane po kilka MB.
3. **Strażnik limitu:** co godzinę liczy rozmiar; po przekroczeniu usuwa kolejno logi, dane pomocnicze, najstarsze transakcje, potem zwalnia miejsce w SQLite (`VACUUM`). Otwartych pozycji, stanu i śladu LIVE nie rusza.

Baza z serwera (~6 GB) nie trafia na telefon. Apka zaczyna od pustej.

## Wydajność

Bot głównie czeka na sieć, więc na telefonie liczą się bateria i pamięć.

- APK bez numpy, pandas i scikit-learn (importy ML w bocie są już leniwe).
- Profil "telefon" w ustawieniach: rzadsze ceny otwartych pozycji (`POSITION_TICK_SEC` z 2 s na 10 s), wyłączone zadania z punktu 1.
- Panel: odświeżanie tylko na widocznym ekranie (już jest), `WebView` wstrzymany w tle, rzadsze odświeżanie, poprawki układu na wąskim ekranie.
- Najpierw pomiar na telefonie (procesor, RAM, bateria z godziny pracy), potem dalsze zmiany. Kodu bota nie przerabiamy "pod ARM" na zapas.

## Bezpieczeństwo

- v1 działa w trybie `quote`: transakcje na papierze, bez klucza portfela na telefonie.
- LIVE to osobny etap: klucz w Android Keystore i blokada przed równoległym botem na serwerze z tym samym portfelem.
- Panel słucha tylko na `127.0.0.1` i wymaga tokenu (inne apki na telefonie widzą ten port).

## Kolejność

1. Szkielet: apka z usługą w tle i panelem, sprawdzenie drugiego procesu i wheela `solders`.
2. Sterowanie botem z panelu.
3. Limit danych i profil "telefon".
4. Układ panelu i pomiar na telefonie.

## Sprawdzenie

- Test: po sztucznym zapełnieniu danych strażnik schodzi poniżej limitu i nie rusza otwartych pozycji.
- Na telefonie: bot pracuje noc ze zgaszonym ekranem, bez dziur w pętli.
- Istniejące testy przechodzą; wersja serwerowa działa jak dotąd.

## Zostaje dla wykonawcy

Wersje narzędzi (Chaquopy, Gradle, Python), wygląd powiadomienia i ikona, dokładne progi rotacji. Do zbudowania potrzeba Android SDK, a dla `solders` także NDK i Rust.
