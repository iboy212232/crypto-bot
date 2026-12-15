# CryptoBot na Androida: start na nowym komputerze

## 1. Co zainstalować

| | Uwagi |
|---|---|
| Git | |
| Tailscale | Gitea stoi pod adresem Tailscale (`tailscale-ip`), bez tego klon nie przejdzie |
| Android Studio | w SDK Manager: Android 15 (API 35), Build-Tools, Platform-Tools |
| Python 3.10 (64-bit) | z python.org; Chaquopy szuka go przez `py -3.10` |

NDK i Rust nie są potrzebne.

## 2. Pobranie kodu

```powershell
git clone -b android-port http://tailscale-ip:3000/vibecoding/cryptobot.git
```

## 3. Telefon

Android 8 lub nowszy, 64-bit. Ustawienia → Informacje o telefonie → 7 razy w "Numer kompilacji", potem Opcje programisty → **Debugowanie USB**. Po podpięciu kablem zaakceptuj komunikat na telefonie.

## 4. Build i instalacja

1. Android Studio → Open → folder `android` (nie katalog główny repo).
2. Poczekaj na synchronizację Gradle (pierwsza pobiera Gradle, biblioteki i Pythona). Propozycję aktualizacji AGP odrzuć.
3. Wybierz telefon na górnym pasku i naciśnij Run.

`gradlew` i jego `.jar` nie są w repo. Do builda z terminala uruchom raz zadanie `wrapper` w oknie Gradle.

## 0.1.0-alpha3

- Przy starcie silnik ponownie czyta zmienione ustawienia, również gdy ekran pozycji załadował go przed zapisem. Android odmawia startu w trybie innym niż QUOTE.
- Import odrzuca m.in. wartości poza zakresem SQLite. Błąd zapisu którejkolwiek kategorii wycofuje transakcję baz danych. Dziennik JSONL jest uzupełniany po zatwierdzeniu. Nagłe przerwanie procesu podczas zatwierdzania w trybie WAL nie gwarantuje spójności między plikami.
- Testy lokalne: python -m pytest -q tests/test_android_api.py tests/test_android_entry.py tests/test_android_wallet.py tests/test_data_transfer.py
- Do sprawdzenia na urządzeniu: otwórz zapisane pozycje, zmień kwotę przy zatrzymanym bocie, uruchom go i sprawdź kwotę bazową w logu. Sprawdź również start po zmianie trybu ML.

### Testy trwałości i ML

W katalogu głównym repozytorium uruchom `python tools/check_android_ml.py`. Na Windows testy trwałości wykonuje Python 3 w Ubuntu pod WSL, na Linuksie lokalny Python 3. Testy używają baz tymczasowych. Wymagają m.in. fork, SIGKILL i RLIMIT_FSIZE.

Zestaw ML działa w środowisku Pythona, z którego uruchomiono skrypt. Zainstaluj w nim zależności projektu, pytest i pakiety z `ml/requirements-ml.txt`. Skrypt sprawdza dostępność bibliotek ML przed uruchomieniem pytest. W samym pytest testy wymagające opcjonalnych bibliotek mogą być pomijane. Wynik pełnej weryfikacji powinien mieć zero pominięć.

## Stan poprzedniej wersji na 14.12.2026

- Buduje się i działa na KM1070 (Android 10, arm64). Tylko tryb papier.
- Są ekrany z makiet: Start, transakcje i wykresy, portfel demo i podgląd adresów, kreator, konfiguracja, klucze, doradca AI, samouczek, eksport, import, model ML.
- Bot działa w procesie apki (osobny proces blokuje DuraSpeed na MediaTek; Stop zamyka proces i otwiera ekran na nowo).
- Eksport i import robi `data_transfer.py` (zip z sumami, bez `.env` i kluczy). Panel webowy jeszcze go nie używa.
- Nie ma: limitu danych 200 MB i retencji 30 dni, powiadomień o zdarzeniach, przełącznika "trenuj ML tylko przy ładowaniu".
- Nie sprawdzone: noc ze zgaszonym ekranem, inne urządzenia.

## Co sprawdzić po pierwszym uruchomieniu

- W logu: linia `ML: numpy ...`, potem `Start dex_bot (QUOTE` i kolejne skany.
- Stop z apki i z powiadomienia; po zatrzymaniu ekran pokazuje "Bot zatrzymany".
- Noc ze zgaszonym ekranem (najpierw włącz "Praca w tle bez oszczędzania baterii").

## Dokumenty

- Projekt: `docs/superpowers/specs/2026-12-14-android-port-design.md`
- Plan etapu 1: `docs/superpowers/plans/2026-12-14-android-port-m1.md` (dalej: zadanie 3, pierwszy build)
- Makiety: `docs/design/android/`

## Zasady pracy

