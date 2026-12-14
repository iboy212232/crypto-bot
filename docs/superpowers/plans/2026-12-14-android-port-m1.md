# Android, etap 1: wersja testowa - plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Kroki z polami wyboru.

**Goal:** APK, w którym bot w trybie paper działa w tle, ze Start/Stop i podglądem logu.

**Architecture:** Usługa pierwszoplanowa w procesie `:bot` uruchamia `android_entry.run_bot(data_dir)`. Ekran (Compose) czyta plik logu; API panelu dochodzi w etapie 2.

**Tech Stack:** Kotlin + Jetpack Compose, Chaquopy 17.2, Python 3.10.

**Spec:** `docs/superpowers/specs/2026-12-14-android-port-design.md`

## Global Constraints

- `minSdk` 26, tylko `arm64-v8a`, usługa typu `specialUse`.
- Tryb zawsze `quote`; żadnych kluczy portfela.
- numpy 1.23.3, pandas 2.1.3, scikit-learn 1.3.2, scipy 1.8.1.
- Kod Pythona z katalogu głównego repo, bez kopii w git.
- Commity bez linii współautorstwa (CLAUDE.md).

**Zmiana względem projektu:** `solders` potrzebny jest tylko do LIVE, więc jego import staje się leniwy. Wheel na Androida (Rust, NDK) odpada z v1.

## Review Focus

- Zapisany w `.env` `LIVE_MODE=live`: telefon i tak rusza w `quote` (test w zadaniu 1).
- Ustawienia użytkownika w `.env` wygrywają z profilem "telefon" (test w zadaniu 1).
- Brak sieci przy starcie: pętla bota loguje błąd i działa dalej (sprawdzenie na telefonie).
- System ubija proces `:bot`: ekran pokazuje "zatrzymany", nie "działa" (zadanie 4).
- Log nie rośnie bez końca (test w zadaniu 1).

### Task 1: Wejście Pythona dla telefonu

**Files:** Create `android_entry.py`, `tests/test_android_entry.py`; Modify `jupiter_exec.py` (importy `solders` do miejsc użycia).

**Produces:** `configure(data_dir: str) -> str` (ustawia środowisko, zwraca ścieżkę `bot.log`), `run_bot(data_dir: str) -> None`.

- [x] Testy: `LIVE_MODE` z `.env` = `live` → `quote`; ścieżki w `data_dir`; `.env` wygrywa z profilem; `bot.log` > 2 MB przycięty; `import jupiter_exec` bez `solders`.
- [x] Implementacja; `python -m pytest tests test_position_sizing.py -q` bez nowych błędów.
- [x] Commit.

### Task 2: Narzędzia (wymaga zgody na pobranie)

- [ ] Android Studio + SDK 35 (na D:), JDK z Android Studio, Python 3.10 z `uv`.
- [ ] `gradle wrapper` w `android/`; `android/local.properties` poza gitem.

### Task 3: Projekt `android/`

**Files:** `android/settings.gradle.kts`, `android/build.gradle.kts`, `android/gradle.properties`, `android/app/build.gradle.kts`, `android/app/src/main/AndroidManifest.xml`, `.../MainActivity.kt`, `.../BotService.kt`.

- [x] Pliki szkieletu (bez builda).
- [ ] `./gradlew assembleDebug` → `app-debug.apk`; poprawki do skutku.
- [ ] Commit.

### Task 4: Sprawdzenie na telefonie

- [ ] Instalacja APK; Start → w logu `Start dex_bot (QUOTE` i kolejne skany.
- [ ] Noc ze zgaszonym ekranem, bez przerw w logu dłuższych niż kilka minut.
- [ ] Stop i ubicie procesu → ekran pokazuje "zatrzymany".
- [ ] `import numpy, pandas, sklearn` z procesu `:bot` (linia w logu), rozmiar APK, RAM i bateria z godziny.

## Następne etapy (osobne plany)

API panelu i ekrany z makiet; portfel paper; limit danych; powiadomienia; trenowanie ML.
