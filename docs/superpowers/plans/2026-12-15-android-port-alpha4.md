# Android 0.1.0-alpha4 — plan przeniesienia zmian z main

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Przenieść poprawki PAPER i ML oraz symulację SHADOW z kosztami do aplikacji na Androida. Użytkownik uruchamia ją lokalnie, widzi koszt każdej pozycji i może wstrzymać zakupy bez utraty salda.

**Architecture:** Jeden silnik Pythona w istniejącym `BotService`. Compose wywołuje `android_api.py` przez Chaquopy. Portfele telefonu są odrębne od serwera. Panel HTTP, Docker i odbiornik Helius nie są potrzebne do działania aplikacji.

**Tech Stack:** Kotlin, Jetpack Compose, Chaquopy, Python 3.10, SQLite, pytest. Ścieżki Kotlin poniżej są względne wobec `android/app/src/main/java/pl/cryptobot/`.

**Spec:** [Projekt Android v1](../specs/2026-12-14-android-port-design.md), [stan alpha3](../../../android/README.md), [model SHADOW w fe0d6c8](http://tailscale-ip:3000/vibecoding/cryptobot/src/commit/fe0d6c8b751d92ef6247e3bb957276d755ff6168/docs/SHADOW_WALLET.md).

## Stan Git i decyzja o integracji

Sprawdzono 15.12.2026. Baza Androida to `4b9020f`, źródło zmian to `main@e284e54`, wspólny przodek to `712b922`. Od rozwidlenia Android ma 23 własne commity, main ma 34, łącznie z dwoma scaleniami. Wszystkie zmiany z `feat/live-readiness@fe0d6c8` są już w main. Cztery późniejsze commity dotyczą powiadomień i webhooka.

**Rekomendacja:** utworzyć `feat/android-shadow-alpha4` od Androida i raz scalić przypięty main. Nie powtarzać sześciu cherry-picków LIVE. Próba `git merge-tree --write-tree --name-only 4b9020f e284e54` wykazała jeden konflikt w `tests/test_shadow_wiring.py`. Obie wersje tworzą tę samą blokadę i pustego klienta. Automatyczne scalenie pliku nie dowodzi zgodności działania.

| Źródło | Decyzja dla telefonu |
|---|---|
| `1b7ca0e`, `a4c9383` | Przenieść księgowanie PAPER, powiązanie decyzji ML, poprawki raportów i pamięci. Zachować mobilny filtr transferów. |
| `29a45ed`, `35f3a30` | Zachować dwie paczki GeckoTerminal i izolację błędów pozycji oraz kroków pętli. |
| `d732c32`, `71312c3` | Wykorzystać diagnostykę i rozdzielenie podglądu od zapisu. Pominąć kreator prawdziwego portfela. |
| `bf963f8` | Przepisać odtwarzanie historii z JS na Python. Za punkt odniesienia przyjąć `tests/live_wallet.cjs`. |
| `aa2b890` | Wspólny silnik SHADOW, SQLite, stany pauzy, raport strategii i ML. Warstwa prezentacji w Compose. |
| `bb2c682`, `fe0d6c8` | Wspólny limiter Jupiter, świeże wyceny, depozyt ATA, priorytet, progi i rozbicie kosztów. |
| `0b2a0fb`, `b1e9caa`, `aaa1416` | Przenieść zasadę jednego powiadomienia na zdarzenie. Telefon używa lokalnych powiadomień. |
| `9cc50fa` i jego gałąź, `816bcbb`, `e284e54` | Pozostawić odbiornik Helius, telemetrię webhooka i nadzorcę WWW po stronie serwera. Nie uruchamiać ich w aplikacji. |
| `a7a9596`, `dee4507`, `a2ae5ef`, `fdf6fc2`, `74699ce`, `fffda99` | Zmiany infrastruktury i panelu trafiają do historii przez merge. Bez mobilnego Postgresa, kontenerów i nowych usług. |

## Global Constraints

- Zachować `minSdk = 26`, `compileSdk = 35`, `targetSdk = 35`, `arm64-v8a`, Java 17 i wersje pakietów ML z `android/app/build.gradle.kts`.
- Wymusić `LIVE_MODE=quote` i puste `LIVE_CONFIRM`. Żadnego klucza portfela, podpisywania, wysyłania swapów ani copy tradingu. Zachować opcjonalny import `solders`.
- Utrzymać `POSITION_TICK_SEC=10` jako domyślną wartość profilu telefonu. Ekrany odświeżać wyłącznie w trakcie wyświetlania. Nie łączyć lokalnej bazy z bazą serwera.
- Planowane limity projektu to 200 MB, retencja zamknięć 30 dni i zdarzeń skanera 48 h. Alpha3 nie ma pełnego strażnika miejsca. Nie usuwać stanu otwartych pozycji ani danych potrzebnych do odtworzenia sald.
- Domyślny PAPER po aktualizacji i SHADOW włączany świadomie na urządzeniu to propozycja dla alpha4. Nie zmieniać ustawień serwera.

## Review Focus

1. Importowane transakcje nie sterują wyborem strategii ani nie generują wejść SHADOW — zadania 1 i 4.
2. Stop, ponowny start i przerwanie procesu między sygnałem a wyceną nie dublują pozycji — zadania 2 i 3.
3. Brak rozszerzenia JSON w SQLite lub brak RPC nie może wyzerować raportu i portfela — zadanie 3.
4. Polski separator dziesiętny i zmiana ekranu podczas edycji nie zmieniają wielkości zlecenia — zadanie 5.
5. Zapełnienie pamięci, odmowa powiadomień i wygaszony ekran nie powodują cichej utraty danych — zadania 6 i 7.

## Kolejność commitów

Każdy etap kończy się osobnym commitem na gałęzi roboczej. Ścieżki testów Pythona uruchamiać od katalogu głównego repozytorium. Przed zmianą zachowania uruchomić nowy test i potwierdzić właściwą przyczynę błędu, po zmianie powtórzyć ten sam test.

### 1. `merge: zintegruj main e284e54 z Android alpha3`

**Pliki:** `tests/test_shadow_wiring.py`, `dex_bot.py`, `jupiter_exec.py`, `memory.py`, `ml/ml_base/train.py`, `tests/test_data_transfer.py`.

- [ ] Sprawdzić czystość drzewa i odświeżyć referencje. Jeśli któryś z dwóch końców się zmienił, ponowić próbę scalenia i zaktualizować zakres.
- [ ] Zapisać wynik testów bazowych alpha3. Wykonać na czystym checkout:

```powershell
git switch -c feat/android-shadow-alpha4 4b9020f
git merge --no-ff --no-commit e284e54
```

- [ ] W `EngineHookTests.engine()` ustawić osobno `e._copy_quote_client = None` i `e._jup_adapter_lock = threading.Lock()`. Nie zastępować całego testu jedną stroną. Sprawdzić `git diff --name-only --diff-filter=U` po oznaczeniu rozwiązania.
- [ ] Zweryfikować zachowanie `source != "transfer"`, atomowego importu z `7d67e8d`, treningu wielu strategii z `4b9020f` i startu bez `solders`. Dodać regresję dla importu, który miałby zmienić championa.
- [ ] Uruchomić `python -m pytest -q tests/test_android_api.py tests/test_android_entry.py tests/test_android_wallet.py tests/test_data_transfer.py tests/test_shadow_wiring.py tests/test_paper_issues.py tests/test_loop_resilience.py tests/test_copy_timeout_multi.py`. Po zgodności z bazą zatwierdzić merge. Nie wydawać APK z pośredniego scalenia.

### 2. `android: odizoluj profil telefonu i cykl życia SHADOW`

**Pliki:** `android_entry.py`, `dex_bot.py`, `shadow_wallet.py`, `BotService.kt`, `tests/test_android_entry.py`, nowy `tests/test_android_shadow.py`.

- [ ] Testować start mimo ustawień LIVE w pliku, dwukrotne Start, Stop z powiadomienia i ponowny start po zmianie ustawień. Asercje obejmują zero uruchomień listenera Helius, copy, ntfy i nadzorcy serwerowego.
- [ ] W `android_entry.configure(data_dir)` ustawić jawny profil telefonu przed importami. W `dex_bot.main()` oddzielić zadania właściwe serwerowi. Zachować serwerowe wartości domyślne. Wyłączyć zbędny zapis starego dziennika JSONL niezależnie od nowego portfela.
- [ ] Rozdzielić tworzenie bazy od decyzji o przyjmowaniu sygnałów. Nowa baza telefonu startuje w `paper`, istniejąca zachowuje tryb. Pauza zatrzymuje zakupy, ale nadal monitoruje wyjścia. Stop całej usługi zatrzymuje również monitoring. Po restarcie odtworzyć pozycje przed przyjęciem nowych sygnałów.
- [ ] Sprawdzić `python -m pytest -q tests/test_android_entry.py tests/test_android_shadow.py tests/test_shadow_wiring.py`. Jeden proces, jeden worker, jeden współdzielony adapter wycen. Zatwierdzić commit.

### 3. `android: udostępnij portfele SHADOW i rozliczenia przez Chaquopy`

**Pliki:** `android_api.py`, `shadow_wallet.py`, `shadow_costs.py`, `ml/ml_base/jupiter_quote.py`, `tests/test_android_shadow.py`, `tests/test_shadow_wallet.py`.

- [ ] Dodać testy pustego katalogu, odczytu po restarcie, starej rewizji, odrzucenia `mode=live` i braku SQL `json_extract`. Zasymulować utratę sieci po sygnale SL.
- [ ] Wystawić `shadow_state(data_dir) -> str` oraz `shadow_update(data_dir, changes_json) -> str`. JSON zwraca `ok`, `config`, `revision`, `wallets`, `history`, `heartbeat`, `seconds`, a przy błędzie `ok=false` i `message`. Oprzeć się na `database`, `report` i `configure` w `shadow_wallet.py`. Odczyt przed pierwszym startem ma pokazać stan początkowy bez uruchamiania bota.
- [ ] Zapisywać w `filesDir/shadow_wallet.sqlite3`. Koszty i salda przesyłać w całkowitych lamportach. Obsłużyć brak funkcji JSON w środowisku docelowym przez agregację w Pythonie lub kolumny liczbowe. Starsze rekordy bez szczegółów prezentować jako brak rozbicia.
- [ ] Przetestować 0,1 SOL na strategię, 0,005 SOL na zakup, rezerwę 0,02 SOL, limit 500 pb, poślizg 30 pb na stronę i opóźnienie 1500 ms. Zwrot depozytu ATA nie zmienia PnL. Brutto minus dodatkowe koszty daje netto. Odpowiedź HTTP 200 z pozostałym limitem dopuszcza kolejną wycenę zgodnie z limiterem.
- [ ] Uruchomić `python -m pytest -q tests/test_android_shadow.py tests/test_shadow_wallet.py ml/tests/test_copy_stage2.py`. Zatwierdzić po potwierdzeniu trwałości oczekującej sprzedaży.

### 4. `android: odtwarzaj historię PAPER bez zmiany salda`

**Pliki:** nowy `android_replay.py`, `android_api.py`, nowy `tests/test_android_replay.py`. Wzorzec zachowania w `gui/index.html` i `tests/live_wallet.cjs` z main.

- [ ] Przygotować identyczną próbę dla JS i Pythona. Objąć nakładające się pozycje, minimum rezerwy, zmianę dnia w Europe/Warsaw, stratę ponad 100%, blokadę po spadku od szczytu i dane z importu.
- [ ] Wystawić `replay(data_dir, options_json) -> str`. Pobierać wiersze z czasami wejścia i wyjścia oraz ramieniem bezpośrednio z lokalnego ledgera tylko do odczytu. Skrócone `android_api.state().trades` nie zawiera potrzebnych pól. Użyć ostatnich 200 lokalnych zamknięć, wskazać okres próby i oddzielić dodatkowy koszt od kosztów już ujętych w PAPER.
- [ ] Zwrócić saldo, maksymalny spadek, wykonane i pominięte operacje z powodami. Potwierdzić brak zapisu do obu portfeli i brak zapytań sieciowych. Uruchomić `node tests/live_wallet.cjs` oraz `python -m pytest -q tests/test_android_replay.py`. Zatwierdzić commit.

### 5. `android: dodaj ekran SHADOW, koszty i porównanie strategii`

**Pliki:** `Ui.kt`, `Wallet.kt`, nowy `Shadow.kt`, istniejący most `python(...)` w `Forms.kt`.

- [ ] Najpierw sprawdzić, że obecne trzy zakładki nadal prowadzą do właściwych ekranów. W `SectionTabs` dodać czwartą pozycję. W `Tab.TRADES` jawnie przypisać indeks 2 do obserwowanych adresów, a 3 do `ShadowScreen`.
- [ ] Dodać widoki „Na bieżąco” i „Historia PAPER”. Pokazać stan procesu, salda czterech strategii, depozyt ATA, koszty brutto/netto, historię pozycji, limity, trafność i błąd prognoz ML. Brak prognozy oznaczyć kreską. Wykres `curve` jest szeregiem lamportów według zamknięć, a `ValueChart` oczekuje par czasu i USD. Użyć osobnego wykresu SOL.
- [ ] Dodać PAPER, SHADOW i pauzę zakupów. Zapis używa rewizji, a awaryjna pauza przesyła samo `{"mode":"paused"}`. Odrzucić zapis niepoprawnych kwot. Przeliczać przez `BigDecimal` i `Long`. Sprawdzić, że `0,005` i `0.005` dają 5 000 000 lamportów, a 500 pb pozostaje 500.
- [ ] Odświeżać tylko widoczny ekran przez `Dispatchers.IO`. Odświeżenie nie może nadpisać formularza. Sprawdzić obrót urządzenia, konflikt rewizji, brak sieci i wąski ekran. Po udanym buildzie debug zatwierdzić commit.

### 6. `android: dodaj lokalne alerty i kontrolę zajętości danych`

**Pliki:** `BotService.kt`, `android/app/src/main/AndroidManifest.xml`, `android_entry.py`, `android_api.py`, nowy `android_storage.py`, `shadow_wallet.py`, `data_transfer.py`, nowe `tests/test_android_storage.py`.

- [ ] Przetestować dwa dostarczenia tego samego identyfikatora oraz ponowny start po Stop. Zdarzenie zakupu, sprzedaży, utraty wyceny lub limitu ma dać pojedyncze lokalne powiadomienie. Odmowa powiadomień nie może zatrzymać księgowania.
- [ ] Podłączyć callback zdarzeń z `shadow_wallet.start` do lokalnych kanałów Androida. Rozdzielić powiadomienia od stałego komunikatu usługi. Bez komunikacji z ntfy na telefonie.
- [ ] Objąć bazę SHADOW kontrolą miejsca co godzinę. Przed retencją 30 dni zachować sumy i liczniki strategii, bo obecne `report()` liczy je ze wszystkich wierszy. Sprawdzić ponowne czyszczenie, awarię w trakcie, pełny dysk i ochronę otwartych pozycji. Jeśli nie da się odzyskać miejsca, zgłosić problem i wstrzymać nowe zakupy.
- [ ] Potwierdzić, że import i eksport pomijają aktywne portfele SHADOW, sekrety i ustawienia RPC. Uruchomić `python -m pytest -q tests/test_android_storage.py tests/test_data_transfer.py tests/test_shadow_wallet.py`. Zatwierdzić commit.

### 7. `android: przygotuj 0.1.0-alpha4 i raport z urządzenia`

**Pliki:** `android/app/build.gradle.kts`, `android/README.md`, nowy `docs/reports/ANDROID_ALPHA4.md`.

- [ ] Ustawić proponowane `versionCode = 4`, `versionName = "0.1.0-alpha4"`. Sprawdzić zawartość `syncPython` pod kątem nowych modułów, braku baz, sekretów i testów. Nie dodawać zależności do podpisywania transakcji.
- [ ] Uruchomić `python tools/check_android_ml.py` zgodnie z instrukcją WSL, następnie `python -m pytest -q tests ml/tests/test_copy_stage2.py` i trzy skrypty Node w `tests/` — `live_preview.cjs`, `live_wallet.cjs`, `shadow_panel.cjs`. Udokumentować pominięcia. Dla kontroli trwałości i ML wymagane zero pominięć.
- [ ] Zbudować debug w Android Studio z katalogu `android`. Repozytorium nie zawiera wrappera. Po jego wygenerowaniu uruchomić z tego katalogu `.\gradlew.bat :app:assembleDebug :app:lintDebug`.
- [ ] Na KM1070 lub innym arm64 sprawdzić aktualizację alpha3 bez utraty historii i czystą instalację. Przetestować Stop z aplikacji i powiadomienia, ponowny start, zmianę Wi-Fi, zamknięcie procesu przy otwartej pozycji oraz noc z wygaszonym ekranem. Zanotować przerwy heartbeat, zużycie baterii, pamięci i danych.
- [ ] Zatwierdzić raport i wersję dopiero po testach. Wystawić PR z gałęzi roboczej do `android-port`. W razie regresji zostawić alpha3 jako wydanie bieżące. Nie obiecywać pracy ciągłej przed pomiarem na urządzeniu.
