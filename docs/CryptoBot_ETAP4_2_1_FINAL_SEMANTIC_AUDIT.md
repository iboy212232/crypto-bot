# CryptoBot — Etap 4.2.1: Finalny audyt semantyczny

## Cel

Wykonaj mały, ukierunkowany audyt po Etapie 4.2. Zweryfikuj cztery ryzyka wskazane w rozszerzonym raporcie:
1. fail-closed dla potwierdzenia `TOKEN_MINT`;
2. poprawne scalanie i liczenie częściowych `SourceCoverageInterval`;
3. rzeczywisty dowód przetrwania tokena przez pełne 24 godziny;
4. zakres pokrycia źródeł/protokołów wymagany do nadania negatywnej etykiety migracji.

Nie przebudowuj pipeline'u. Sprawdź aktualny kod, napraw rzeczywiste błędy, dodaj testy semantyczne i udokumentuj ograniczenia. Nie zakładaj, że uwagi z raportu są automatycznie błędami — zweryfikuj je na aktualnym HEAD.

## Kontekst

- Etap 4.2: commit `14ff6c1`.
- Rozszerzony raport wskazuje HEAD `8720646`.
- `CONTRACT_VERSION = 2`.
- Kalkulatory: `features_4_2`, `labels_4_2`.
- Kontrakt pokrycia: `SourceCoverageInterval`.
- Testy semantyczne: `ml/tests/test_etap4_2_semantics.py`.
- Raport: `docs/reports/HISTORICAL_DATA_STAGE4_2_EXTENDED_AUDIT_REPORT.md`.

Przed pracą sprawdź `git status`, HEAD i rzeczywiste ścieżki. Nie nadpisuj niezatwierdzonych ani przeniesionych dokumentów. Repozytorium mogło się zmienić od czasu raportu.

## Zasady bezwzględne

1. Rozwijaj istniejący `ml/ml_base/historical/`; nie twórz drugiego pipeline'u.
2. Nie zmieniaj `dex_bot.py`, strategii, execution, portfolio allocator, risk engine ani PAPER/LIVE.
3. Nie zmieniaj `RESEARCH_ONLY` ani `can_place_trade=False`.
4. Nie uruchamiaj sieci, masowego importu, treningu ani backtestu.
5. Testy offline, deterministyczne.
6. Brak dowodu oznacza `UNKNOWN`, `SOURCE_BLOCKED`, `CENSORED` lub odpowiednik, nigdy automatyczne `VALID`.
7. Nie osłabiaj testów. Sprawdzaj wartość, status, reason i provenance.
8. Nie fabrykuj coverage, survival evidence ani relacji migracji.
9. Zachowaj provenance i wersjonowanie. Zmiana semantyki wymaga wersji kalkulatora i notatki migracyjnej.
10. Oddziel „kod działa poprawnie” od „dostępne dane pozwalają policzyć etykietę”.

---

# A. TOKEN_MINT — fail-closed

### Ryzyko

Raport pokazuje:

```python
status = str(event.get("status", "CONFIRMED") or "CONFIRMED").upper()
```

oraz dopuszczenie braku obiektu `provenance`. Może to powodować uznanie eventu bez jawnego potwierdzenia za prawdziwe utworzenie tokena.

### Wymagania

1. Prześledź kontrakt eventu od normalizera do `_is_confirmed_mint_event()`.
2. Ustal, czy normalizer gwarantuje jawny status i provenance potwierdzające semantykę mintu.
3. `TOKEN_MINT` może potwierdzać utworzenie tylko, gdy typ, mint, jawny status, provenance i czas są zgodne.
4. Brak `status`, pusty status, brak wymaganej provenance, `normalizer_confirmed=False`, `INFERRED`, `UNKNOWN` lub nieznany status nie mogą dawać `token_age=VALID`.
5. Nie dodawaj arbitralnego wymogu, jeśli wcześniejszy kontrakt gwarantuje daną właściwość — w takim przypadku dodaj test integracyjny potwierdzający gwarancję.
6. Nie używaj domyślnego `"CONFIRMED"` jako dowodu.
7. Zachowaj rozdzielenie `token_age` i `time_since_first_observed`.

### Testy

- jawny status + prawidłowa provenance + zgodny mint → `VALID`;
- brak/pusty status → `UNKNOWN`;
- brak wymaganej provenance → `UNKNOWN`, chyba że wcześniejszy kontrakt gwarantuje ją w sposób testowany;
- `normalizer_confirmed=False`, `INFERRED`, `UNKNOWN`, nieznany status → `UNKNOWN`;
- inny mint → nie wpływa na badany token;
- dwa sprzeczne czasy mintu → `UNKNOWN`;
- mint po snapshot time → nie wpływa na snapshot.

---

# B. SourceCoverageInterval — częściowe interwały

### Ryzyko

Raport pokazuje wybór wyłącznie interwałów, które samodzielnie obejmują całe okno:

```python
if st <= start and en >= end:
    out.append(iv)
```

Może to odrzucać sąsiadujące interwały, które łącznie pokrywają część lub całość okna.

### Wymagania

1. Zweryfikuj kontrakt `SourceCoverageInterval` i statusy.
2. Dla okna `[start,end]` oblicz przecięcie każdego interwału z oknem.
3. Dla jednego źródła: sortuj, przycinaj do okna, scalaj nakładające się/stykające interwały zgodnie z przyjętą konwencją granic czasu.
4. Nie licz nakładających się minut wielokrotnie.
5. `PARTIAL`, `GAP`, `UNKNOWN` nie są potwierdzonym pokryciem.
6. Nie łącz różnych `source_id` bez jawnej, zweryfikowanej reguły agregacji określającej zakres protokołów i brak dublowania.
7. Nie deklaruj kompletności całego rynku, jeśli coverage nie określa zakresu protokołów/market coverage.
8. Udokumentuj, czy interwały są `[start,end)`, `[start,end]` czy inne; zachowaj jedną konwencję.
9. Rozróżnij brak metadanych, częściowe pokrycie, pełne pokrycie i jawny gap.
10. Brak metadanych → `UNKNOWN`, a nie pozornie pewne 0%.

### Testy

- jeden interwał pokrywa całe okno → 100%;
- dwa stykające się interwały jednego źródła razem pokrywają okno → 100%;
- dwa rozłączne interwały → poprawny procent i luka;
- interwały nakładające się → bez podwójnego liczenia;
- interwał wykraczający poza okno → poprawne przycięcie;
- `PARTIAL`/`GAP`/`UNKNOWN` nie są potwierdzonym coverage;
- brak interwałów → `UNKNOWN`;
- różne źródła bez reguły agregacji → `UNKNOWN`;
- jeden protokół nie daje pełnego coverage, jeśli label wymaga wielu;
- granice czasu testowane zgodnie z konwencją.

---

# C. survived_24h — dowód całego okresu

### Ryzyko

Pojedynczy `survival_evidence` w dowolnym miejscu `(T,T+24h]` nie dowodzi przetrwania przez całe 24 godziny.

### Wymagania

1. Odczytaj definicję `survived_24h` z rejestru i sprawdź zgodność kodu.
2. Zdefiniuj operacyjnie survival. Jeśli definicja jest niejednoznaczna, nie zgaduj.
3. Jeśli survival oznacza utrzymanie możliwości handlu/płynności przez pełne 24h, wymagaj wiarygodnych danych potwierdzających wymagany stan w całym okresie lub zatwierdzonego monitoringu z potwierdzonym coverage.
4. Pojedynczy swap, pool create, quote lub event aktywności nie dowodzi survival przez 24h.
5. Ustal, czy definicja wymaga stanu na końcu horyzontu czy ciągłości przez cały okres. Nie zmieniaj semantyki po cichu.
6. Uwzględniaj zamknięcie rynku/puli, brak płynności i migrację tylko, jeśli są wiarygodnie znormalizowane i przewiduje to definicja.
7. Brak dowodu → `SOURCE_BLOCKED`, `UNKNOWN` lub `CENSORED`, nigdy `VALID_POSITIVE`.
8. Jeśli dostępne dane nie pozwalają obliczyć survival, pozostaw etykietę zablokowaną i opisz proponowaną definicję do zatwierdzenia. Nie wdrażaj arbitralnej semantyki.

### Testy

- pojedynczy swap w pierwszej godzinie, brak dowodu na końcu/ciągłość → brak `VALID_POSITIVE`;
- aktywność na początku i końcu bez dowodu wymaganej ciągłości → brak `VALID_POSITIVE`;
- pełny dowód zgodny z zatwierdzoną definicją → `VALID_POSITIVE`;
- potwierdzone zakończenie przed końcem → wynik zgodny z definicją;
- brak źródeł evidence → `SOURCE_BLOCKED`;
- brak pełnego coverage/horyzontu → `CENSORED`/`SOURCE_BLOCKED`.

---

# D. migration_observed_24h — pokrycie wszystkich właściwych celów migracji

### Ryzyko

Brak `CONFIRMED` lifecycle edge przy ogólnym `coverage_full` nie dowodzi braku migracji do protokołu, którego źródło nie obserwuje.

### Wymagania

1. Ustal protokoły/launchpady/rynki objęte definicją migracji.
2. Zdefiniuj wymagany zestaw źródeł i protokołów dla etykiety negatywnej.
3. `VALID_NEGATIVE` wolno zwrócić tylko, gdy cały horyzont jest potwierdzony, coverage obejmuje wszystkie protokoły/rynki w zakresie, a źródła potrafią wykrywać wymagane relacje migracji.
4. Pokrycie jednego źródła/protokołu nie oznacza pokrycia wszystkich możliwych celów migracji.
5. `VALID_POSITIVE` wymaga potwierdzonej krawędzi z poprawnym tokenem, celem, timestampem w horyzoncie, statusem `CONFIRMED` i provenance.
6. `INFERRED`, niejednoznaczne lub pozbawione provenance krawędzie nie dają pozytywu.
7. Jeśli coverage nie opisuje protokołów lub wymagany zestaw źródeł jest niekompletny, brak edge → `SOURCE_BLOCKED`/`UNKNOWN`, nie `VALID_NEGATIVE`.
8. Nie zakładaj, że obecna lista protokołów jest kompletna. Jeśli nie da się tego wykazać, negatywna etykieta pozostaje zablokowana.

### Testy

- brak edge + pełne coverage jednego protokołu, definicja obejmuje kilka → `SOURCE_BLOCKED`;
- brak edge + pełne coverage wszystkich protokołów jawnego kontraktu → `VALID_NEGATIVE`;
- potwierdzony edge z właściwą provenance w horyzoncie → `VALID_POSITIVE`;
- `INFERRED` → nie jest pozytywem;
- edge bez provenance lub z niezgodnym mintem → nie jest pozytywem;
- brak zakresu protokołów w coverage → nie może dać `VALID_NEGATIVE`;
- luka w jednym wymaganym protokole → `CENSORED`/`SOURCE_BLOCKED`.

---

# E. Rejestry i kontrakty

1. Upewnij się, że `feature_registry.py` i `label_registry.py` opisują rzeczywiste wymagania i semantykę kalkulatorów.
2. Każda etykieta musi mieć definicję, horyzont, wymagane dane, wymagane coverage (jeśli dotyczy), zasady cenzury, status implementacji i wersję kalkulatora.
3. Jeśli `survived_24h` lub `migration_observed_24h` nie mogą być rzetelnie obliczane, oznacz je jako `SOURCE_BLOCKED`/nieaktywne do czasu spełnienia warunków.
4. Nie usuwaj etykiet tylko po to, aby testy przechodziły.
5. Zmiana semantyki wymaga wersji kalkulatora i notatki migracyjnej.
6. Brak danych nie może być mapowany na `VALID_NEGATIVE`.

# F. Testy i weryfikacja

Dodaj co najmniej:
- 9 testów TOKEN_MINT;
- 11 testów coverage;
- 6 testów survival;
- 7 testów migration;
- testy spójności rejestrów i kontraktów.

Testy sprawdzają wartość, status, reason i provenance.

Uruchom:

```bash
python -m unittest ml.tests.test_etap4_2_semantics -v
python -m unittest discover -s ml/tests -p 'test_historical*.py'
python -m unittest discover -s ml/tests -p 'test_*.py'
python -m unittest discover -s tests -p 'test_*.py'
```

Dla pełnych testów użyj izolowanej bazy runtime zgodnie z poprzednim audytem. Nie kopiuj aktywnej bazy ani `.env` do repozytorium i nie ujawniaj sekretów. Jeśli używasz baseline DB, korzystaj z bezpiecznej kopii testowej bez sekretów.

Porównaj błędy z baseline. Rozdziel regresje, istniejące błędy i błędy zależne od lokalnego stanu bazy. Nie nazywaj błędu „niezwiązanym” bez reprodukcji i porównania.

# G. Raport końcowy

Utwórz:

`docs/reports/HISTORICAL_DATA_STAGE4_2_1_FINAL_AUDIT_REPORT.md`

Raport musi zawierać:
1. HEAD, baseline i status repozytorium przed zmianami;
2. wynik audytu obszarów A–D;
3. zmienione pliki i funkcje;
4. dokładne definicje kontraktów/statusów;
5. przykłady wejście → wynik, w tym przypadki negatywne;
6. pełne komendy i wyniki testów;
7. porównanie z baseline;
8. pozostałe `SOURCE_BLOCKED`/`UNKNOWN`;
9. potwierdzenie braku zmian w trading runtime, risk engine, PAPER/LIVE i uprawnieniach ML;
10. status `DONE`, `PARTIAL` albo `BLOCKED`.

## Kryteria akceptacji

Etap 4.2.1 może być `DONE`, gdy:
- `TOKEN_MINT` jest potwierdzany fail-closed;
- częściowe interwały są poprawnie scalane i liczone;
- agregacja źródeł/protokołów jest jawna i bezpieczna;
- `survived_24h` nie daje pozytywu na podstawie pojedynczego eventu;
- negatywna migracja wymaga pełnego pokrycia wszystkich protokołów objętych definicją;
- testy semantyczne i historyczne przechodzą;
- raport odpowiada faktycznemu kodowi.

Jeśli brak danych uniemożliwia obliczenie etykiety, można uznać kontrakt i zabezpieczenia kodu za naprawione, ale etykieta ma pozostać `SOURCE_BLOCKED`. Wyraźnie oddziel poprawność kodu od dostępności danych.

# Granice Etapu 4.2.1

Po zakończeniu:
- NIE rozpoczynaj Etapu 5 automatycznie;
- NIE buduj finalnego datasetu treningowego;
- NIE uruchamiaj treningu ani backtestu;
- NIE wykonuj masowego importu;
- NIE podłączaj cech/etykiet do trading runtime;
- NIE zmieniaj `RESEARCH_ONLY` ani `can_place_trade=False`;
- NIE włączaj LIVE.

Zakończ raportem i listą blokad. Poczekaj na osobną akceptację.
