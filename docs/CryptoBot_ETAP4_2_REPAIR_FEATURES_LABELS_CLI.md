# CryptoBot — Etap 4.2: Naprawa semantyki cech, etykiet i CLI

## Cel

Naprawić błędy semantyczne wykryte w audycie Etapu 4.1. Celem nie jest dodanie nowych funkcji tradingowych, lecz zapewnienie, że cechy i etykiety historyczne opisują rzeczywiste, potwierdzone zjawiska rynkowe oraz nie wprowadzają przecieku danych.

Etap 4.2 ma zakończyć się wiarygodnym, powtarzalnym generowaniem cech i etykiet na danych offline. Nie oznacza to jeszcze zgody na trening modelu, masowy import danych ani integrację z trading runtime.

## Zasady bezwzględne

1. Rozwijaj istniejący pakiet `ml/ml_base/historical/`. Nie twórz drugiego pipeline'u.
2. Przed zmianami przejrzyj aktualny kod, rejestry, testy i raport Etapu 4.1.
3. Nie zmieniaj `dex_bot.py`, strategii, execution, portfolio allocator, risk engine ani ścieżek PAPER/LIVE.
4. Nie włączaj LIVE ani żadnej możliwości autoryzowania transakcji przez ML.
5. Nie wykonuj masowego pobierania danych ani zapytań sieciowych. Testy mają działać offline na fixture'ach.
6. Nie oznaczaj danych jako `VALID`, jeżeli ich znaczenie nie jest potwierdzone.
7. Brak dowodu nie oznacza wartości zero, wyniku negatywnego ani kompletnej obserwacji. Używaj jawnych statusów `UNKNOWN`, `INSUFFICIENT_DATA`, `CENSORED`, `SOURCE_BLOCKED` lub istniejących odpowiedników.
8. Nie usuwaj surowych danych ani provenance. Każdy wynik musi dać się powiązać z wejściowymi zdarzeniami, wersją schematu i wersją kalkulatora.
9. Zachowaj kompatybilność istniejących kontraktów tam, gdzie jest to bezpieczne. Jeśli zmiana schematu jest konieczna, zwiększ wersję i opisz migrację.
10. Nie poprawiaj raportu przez zmianę samych testów lub osłabienie asercji. Testy mają sprawdzać semantykę wyniku.

---

# Część A — audyt przed zmianami

Przed implementacją:

- przejrzyj `feature_registry.py`, `label_registry.py`, `features.py`, `labels.py`, historyczne kontrakty, CLI, checkpointy, manifesty i testy;
- potwierdź dokładne ścieżki i sygnatury funkcji w aktualnym repozytorium;
- sporządź krótką listę miejsc wymagających zmian;
- nie zakładaj, że raport Etapu 4.1 jest zgodny z aktualnym kodem.

Jeżeli kod różni się od założeń tej instrukcji, dostosuj implementację do faktycznego repozytorium i opisz różnicę w raporcie.

# Część B — czas tokena a czas pierwszej obserwacji

## Problem

`token_age` nie może być wyliczany z najwcześniejszego dostępnego zdarzenia i oznaczany jako `VALID`, jeżeli nie ma potwierdzonego zdarzenia utworzenia tokena. Najwcześniejsze zdarzenie w archiwum może być znacznie późniejsze niż rzeczywiste utworzenie tokena.

## Wymagane zachowanie

1. `token_age` obliczaj wyłącznie na podstawie wiarygodnego, potwierdzonego czasu utworzenia/mintowania tokena, np. odpowiedniego zdarzenia `TOKEN_MINT` z poprawną provenance.
2. Jeżeli potwierdzonego czasu utworzenia nie ma:
   - `token_age.value = null`;
   - status `UNKNOWN` albo odpowiednik;
   - nie podstawiaj zera ani czasu pierwszej obserwacji.
3. `time_since_first_observed` pozostaje osobną cechą i może być liczona od najwcześniejszego wiarygodnego zdarzenia dostępnego w zbiorze.
4. W metadanych/provenance zapisz, z jakiego rodzaju zdarzenia i źródła pochodzi czas.
5. Nie traktuj `TOKEN_MINT` jako potwierdzonego utworzenia, jeśli normalizer nie potrafi wykazać, że zdarzenie rzeczywiście oznacza utworzenie danego mintu.
6. Uwzględnij konflikty timestampów, duplikaty oraz brak strefy czasowej. Nie wybieraj arbitralnie jednej wartości przy konflikcie.

## Testy obowiązkowe

- token z potwierdzonym `TOKEN_MINT` → poprawny `token_age`;
- token bez `TOKEN_MINT`, ale z późniejszym swapem → `token_age` nieznany, `time_since_first_observed` dostępny;
- pierwszy event w archiwum nie jest mintem → nie wolno uznać go za czas utworzenia;
- sprzeczne czasy utworzenia → status niejednoznaczny/UNKNOWN;
- event mintu po czasie snapshotu → nie może wpływać na snapshot.

# Część C — rzeczywista kompletność danych i pokrycie źródła

## Problem

`completeness_1h` i `missing_intervals_1h` nie mogą utożsamiać minut zawierających transakcje z minutami, dla których źródło dostarczyło dane. Brak transakcji może oznaczać brak aktywności, a nie brak danych. Z kolei brak eventów w archiwum nie dowodzi, że źródło obserwowało ten okres.

## Wymagane zachowanie

1. Zidentyfikuj, czy obecny model danych zawiera wiarygodne metadane pokrycia źródła, np.:
   - zakres czasu objęty pobraniem;
   - kompletność partycji/segmentu;
   - watermark źródła;
   - informację o przerwach, błędach lub brakujących partycjach;
   - status walidacji/checksum i pochodzenie danych.
2. Wykorzystuj wyłącznie metadane, które faktycznie potwierdzają pokrycie danego przedziału. Nie wyprowadzaj kompletności z samej liczby eventów.
3. Jeżeli nie ma wiarygodnych metadanych pokrycia:
   - `completeness_*` ma status `UNKNOWN` lub `SOURCE_BLOCKED`;
   - `missing_intervals_*` ma status `UNKNOWN`;
   - nie zwracaj pozornie precyzyjnego procentu.
4. Jeżeli pokrycie jest częściowe, oblicz wartość wyłącznie z jawnie potwierdzonych przedziałów i zapisz metodę oraz źródło metadanych.
5. Rozróżnij:
   - brak aktywności rynkowej w okresie, który źródło potwierdza jako pokryty;
   - brak danych / nieznane pokrycie;
   - znaną przerwę w pokryciu.
6. Nie twórz syntetycznych metadanych pokrycia na podstawie samych zdarzeń.
7. Jeśli potrzebne są nowe kontrakty, dodaj minimalny, wersjonowany kontrakt `SourceCoverageInterval` lub rozszerz istniejący manifest/coverage model. Nie dubluj istniejących struktur.
8. Pokrycie powinno być powiązane co najmniej z `source_id`, zakresem czasu, statusem, identyfikatorem importu/partycji i provenance.

## Testy obowiązkowe

- brak metadanych pokrycia → completeness UNKNOWN, nawet jeśli istnieją eventy;
- potwierdzone pokrycie całej godziny bez transakcji → kompletność może być pełna, aktywność zero;
- potwierdzone pokrycie 45 z 60 minut → częściowe pokrycie zgodne z metadanymi;
- jawna luka źródłowa → luka wykazana jako brak pokrycia;
- duża liczba eventów w jednej minucie nie może sztucznie zwiększyć kompletności;
- dane z dwóch źródeł nie mogą być łączone bez jawnej reguły agregacji i provenance.

# Część D — point-in-time i dostępność danych

1. Cechy snapshotu w chwili `T` mogą używać tylko zdarzeń, których:
   - `event_time <= T`;
   - `observed_at <= T`, jeśli `observed_at` jest dostępne i wymagane dla danego źródła.
2. Jeżeli `observed_at` jest wymagane do udowodnienia dostępności danych, a go brakuje, nie zakładaj automatycznie, że event był znany w chwili `T`. Oznacz wpływające na wynik dane jako niepewne/niekwalifikujące się zgodnie z kontraktem.
3. Rozróżniaj `event_time`, `observed_at` i `ingested_at`. Nie używaj czasu importu jako zamiennika czasu zdarzenia ani czasu dostępności.
4. Zdarzenia z przyszłości, eventy zaobserwowane po `T` i późniejsze korekty nie mogą wpływać na cechy snapshotu.
5. Ustal deterministyczne zachowanie dla niepoprawnych timestampów, braku timezone i konfliktów czasu.
6. Dodaj testy, w których event ma `event_time <= T`, ale `observed_at > T` — taki event nie może przeciekać do snapshotu.

# Część E — poprawa etykiet (labels)

## E1. Ogólne reguły etykiet

1. Każda etykieta musi mieć jawny kontrakt:
   - definicję zdarzenia/warunku;
   - wymagane dane;
   - punkt bazowy;
   - horyzont;
   - sposób obsługi niepełnej obserwacji;
   - status implementacji;
   - wersję kalkulatora.
2. `required_features` lub `required_data` muszą być faktycznie walidowane przed obliczeniem etykiety.
3. Nie zwracaj wartości pozytywnej/negatywnej, jeśli wymagane dane są niekompletne.
4. Brak przyszłych eventów sam w sobie nie jest dowodem wyniku negatywnego.
5. Każdy wynik powinien zawierać `feature_snapshot_id`/`token_id`/`mint`, horyzont, provenance i status.
6. Rozróżniaj co najmniej:
   - `VALID_POSITIVE`;
   - `VALID_NEGATIVE`;
   - `CENSORED`;
   - `INSUFFICIENT_DATA`;
   - `UNKNOWN`;
   - `SOURCE_BLOCKED`.
   Można użyć istniejących nazw statusów, jeśli ich semantyka jest równoważna i udokumentowana.
7. Nie zmieniaj semantyki statusów po cichu.

## E2. `survived_24h`

Obecna logika nie może uznawać tokena za przetrwały tylko dlatego, że horyzont uznano za pełny.

Zdefiniuj „survival” w sposób możliwy do udowodnienia przez dostępne dane. Przykładowo może to być utrzymanie potwierdzonej możliwości handlu/płynności przez wymagany okres, ale nie wolno implementować tego przykładu bez odpowiednich danych i jednoznacznego kontraktu.

Wymagania:
- wskaż, jakie obserwacje potwierdzają survival;
- uwzględnij zamknięcie/usunięcie płynności lub inne zdarzenia kończące survival tylko wtedy, gdy są wiarygodnie znormalizowane;
- jeśli źródła nie pozwalają stwierdzić survival, wynik `SOURCE_BLOCKED`/`UNKNOWN`, a nie pozytywny;
- pełny horyzont obserwacji nie oznacza automatycznie pozytywnego survival.

## E3. `inactivity_24h`

1. Brak eventów w przyszłych 24 godzinach może być uznany za brak aktywności tylko wtedy, gdy istnieje potwierdzone pokrycie źródła przez cały wymagany okres i dla właściwych protokołów/rynków.
2. Jeśli pokrycie jest nieznane lub częściowe, zwróć `CENSORED`, `UNKNOWN` albo `SOURCE_BLOCKED` zgodnie z kontraktem.
3. Zweryfikuj, że wszystkie wymagane metadane/cechy istnieją. Nie odwołuj się do nieistniejącej cechy, takiej jak `completeness_24h`, bez jej zdefiniowania i obliczania.
4. Nie utożsamiaj „braku eventów w zaimportowanym pliku” z „brakiem aktywności tokena”.

## E4. `migration_observed_24h`

1. Samo przyszłe `POOL_CREATE` nie jest dowodem migracji.
2. Wymagaj jawnej relacji lifecycle/migration łączącej właściwy token i rynek/źródło docelowe.
3. Akceptuj wyłącznie relacje o statusie i provenance spełniającym zdefiniowany próg wiarygodności, np. `CONFIRMED`.
4. `INFERRED` nie może być po cichu traktowane jak `CONFIRMED`.
5. Nie łącz tokenów po tickerze, nazwie ani podobieństwie symbolu.
6. Jeśli nie ma potwierdzonej relacji, a pokrycie jest niepełne/nieznane, etykieta nie może być `VALID_NEGATIVE`.

## E5. `drawdown`

1. Zdefiniuj dokładnie, czy etykieta oznacza maksymalny drawdown od wcześniejszego szczytu do późniejszego dołka w horyzoncie.
2. Jeżeli tak, oblicz:
   - uporządkowaną serię wiarygodnych obserwacji cenowych;
   - running peak;
   - największy spadek od wcześniejszego running peak do późniejszej ceny.
3. Nie używaj po prostu `(max_price - min_price) / max_price`, jeśli minimum wystąpiło przed maksimum.
4. Wymagaj poprawnych cen, kolejności czasowej i jednoznacznej waluty/kwotowania.
5. Jeśli baza lub przyszłe obserwacje cenowe są niekompletne, zwróć status niepełnych danych/cenzury.
6. Zapisz, czy wynik jest wartością ułamkową czy procentową; nie mieszaj jednostek.

## E6. `max_return` i etykiety progowe

1. Zdefiniuj cenę bazową w chwili `T` i sposób wyboru obserwacji bazowej.
2. Przyszłe ceny muszą należeć do `(T, T+horizon]`.
3. Oblicz zwrot względem ceny bazowej w spójnej jednostce i walucie.
4. Etykieta progowa, np. osiągnięcie `+50%`, wymaga faktycznej ceny przekraczającej próg, nie samego istnienia dowolnej ceny USD.
5. Obsłuż sytuację, w której stop-loss i target wystąpią w tym samym przedziale/tej samej nierozróżnialnej chwili. Nie wybieraj arbitralnie kolejności.
6. Jeśli nie da się ustalić, czy target czy stop został osiągnięty pierwszy, oznacz wynik jako niejednoznaczny/UNKNOWN.
7. Brak pełnego horyzontu musi skutkować cenzurą, chyba że konkretny pozytywny wynik jest już jednoznacznie zaobserwowany i kontrakt etykiety wyraźnie dopuszcza wcześniejsze rozstrzygnięcie.

# Część F — lifecycle i aktywne pule

1. `active_pools_count` nie może oznaczać po prostu liczby wszystkich zaobserwowanych `POOL_CREATE`.
2. Zdefiniuj, jakie zdarzenia i relacje potwierdzają, że pula była aktywna w chwili snapshotu.
3. Uwzględnij zamknięcia, migracje i usunięcie płynności tylko wtedy, gdy istnieją wiarygodne, znormalizowane zdarzenia.
4. Jeśli nie da się odtworzyć statusu puli, zwróć UNKNOWN/SOURCE_BLOCKED, a nie pozornie dokładny count.
5. Nie zakładaj, że koniec archiwum oznacza zamknięcie tokena lub puli.

# Część G — CLI, zakres dat i limity

Napraw CLI tak, aby deklarowane parametry rzeczywiście wpływały na przetwarzanie.

## Wymagania

1. `features --build`:
   - filtruje wejściowe snapshoty do `--from`–`--to`;
   - filtruje eventy według reguł point-in-time dla każdego snapshotu;
   - respektuje `max_records`, limity i checkpoint;
   - nie zapisuje wyników poza zadeklarowanym zakresem.
2. `labels --build`:
   - filtruje snapshoty do `--from`–`--to`;
   - może czytać przyszłe dane wyłącznie do wyznaczania etykiet dla snapshotów w zakresie;
   - nie może używać przyszłych danych do cech;
   - respektuje `max_records`, checkpoint i limity.
3. `--resume` musi rzeczywiście wznawiać pracę z bezpieczną walidacją checkpointu i wejściowego manifestu.
4. Jeżeli `--resume` nie jest wspierane dla danego trybu, CLI ma jawnie odrzucić flagę, a nie ją ignorować.
5. Rozdziel checkpoint cech i etykiet.
6. Zapisuj wyniki atomowo. Nie oznaczaj zadania jako ukończonego przed weryfikacją zapisu.
7. `--dry-run`/`--plan` nie mogą tworzyć artefaktów wynikowych ani zmieniać stanu importu.
8. Waliduj `--from <= --to`, format timestampów, timezone i wartości limitów.
9. W raporcie CLI pokaż: liczbę wejściowych rekordów, rekordów w zakresie, wygenerowanych wyników, pominiętych, błędnych i statusy jakości.
10. Nie zmieniaj wejściowych plików ani surowych danych.

## Testy CLI

- zakres dat wyklucza snapshoty spoza zakresu;
- przyszłe eventy są dostępne wyłącznie dla generatora etykiet, nigdy dla generatora cech;
- `max_records` jest respektowany;
- `--resume` wznawia poprawny checkpoint;
- zmieniony input/manifest unieważnia niezgodny checkpoint;
- `--dry-run` nie tworzy plików;
- niepoprawny zakres dat kończy się czytelnym błędem;
- zapis przerwany w trakcie nie pozostawia pliku oznaczonego jako ukończony.

# Część H — testy regresyjne i jakościowe

Dodaj testy do istniejących plików testowych lub utwórz nowe zgodnie ze strukturą repozytorium.

Testy muszą być deterministyczne, offline i obejmować co najmniej:

1. token age vs first observed;
2. brak/konflikt mint timestamp;
3. completeness bez coverage metadata;
4. pełne pokrycie bez eventów;
5. częściowe pokrycie i jawne luki;
6. event z `observed_at > snapshot_time`;
7. survival bez dowodu;
8. inactivity przy nieznanym pokryciu;
9. migration tylko przy potwierdzonym lifecycle edge;
10. `POOL_CREATE` bez relacji migracji;
11. drawdown z minimum przed maksimum;
12. drawdown z maksimum przed minimum;
13. target/stop w niejednoznacznej kolejności;
14. wymagane dane nieobecne;
15. cenzura przy niepełnym horyzoncie;
16. filtr zakresu dat;
17. `max_records`;
18. resume i walidacja checkpointu;
19. deterministyczność wyników;
20. provenance i wersjonowanie.

Dodaj także testy negatywne, które celowo dostarczają mylące lub niekompletne dane. Nie ograniczaj się do happy path.

# Część I — weryfikacja całego projektu

Po implementacji uruchom:

- wszystkie testy historyczne;
- pełny zestaw testów ML;
- testy runtime, aby potwierdzić brak regresji;
- statyczne sprawdzenie, czy nie zmieniono trading runtime ani ścieżek LIVE.

Nie ukrywaj testów, które nie przechodzą. Oddziel:
- testy związane z Etapem 4.2;
- istniejące, niezwiązane błędy;
- pominięte testy i powód pominięcia.

Nie deklaruj, że „wszystko działa”, jeżeli testy nie pokrywają rzeczywistych semantycznych przypadków opisanych wyżej.

# Część J — raport końcowy

Utwórz:

`docs/reports/HISTORICAL_DATA_STAGE4_2_REPAIR_REPORT.md`

Raport ma zawierać:

1. Status: DONE / PARTIAL / BLOCKED.
2. Zmodyfikowane i dodane pliki.
3. Każdy znaleziony problem i konkretną naprawę.
4. Dokładne definicje `token_age`, `time_since_first_observed`, completeness, survival, inactivity, migration i drawdown.
5. Wykorzystane źródła metadanych pokrycia; jeśli ich brak — jawne wskazanie SOURCE_BLOCKED/UNKNOWN.
6. Zasady point-in-time i obsługi `observed_at`.
7. Zakresy dat, limity, resume i checkpoint — co zostało rzeczywiście przetestowane.
8. Liczbę testów, dokładne komendy i wyniki.
9. Znane ograniczenia i cechy/etykiety nadal SOURCE_BLOCKED.
10. Potwierdzenie, że nie zmieniono trading runtime, risk engine, PAPER/LIVE ani uprawnień ML do składania zleceń.
11. Przykładowe wejście i wyjście z małego fixture'a, wraz ze statusem jakości.

## Kryteria akceptacji

Etap 4.2 można oznaczyć jako DONE tylko wtedy, gdy:

- token age nie jest zgadywany z pierwszego eventu;
- completeness nie jest wyliczane z samej aktywności eventów;
- point-in-time respektuje dostępność danych;
- etykiety survival/inactivity/migration wymagają rzeczywistego dowodu;
- drawdown jest liczony zgodnie z chronologią;
- niepełne dane skutkują jawnie niepełnym statusem, a nie wynikiem pozytywnym/negatywnym;
- CLI rzeczywiście respektuje zakresy dat, limity i resume;
- testy semantyczne i regresyjne przechodzą;
- raport odzwierciedla faktyczny kod i wyniki testów.

Jeżeli któregokolwiek kryterium nie da się spełnić z powodu braku danych źródłowych lub metadanych, oznacz odpowiedni element jako SOURCE_BLOCKED/UNKNOWN i cały etap jako PARTIAL, jeśli wpływa to na zakres akceptacji. Nie fabrykuj danych ani metadanych, żeby uzyskać status DONE.

---

# Granice tego etapu

Po zakończeniu Etapu 4.2:

- NIE rozpoczynaj treningu ML;
- NIE buduj finalnego datasetu treningowego;
- NIE uruchamiaj backtestu;
- NIE wykonuj masowego importu;
- NIE podłączaj cech ani etykiet do decyzji tradingowych;
- NIE zmieniaj `RESEARCH_ONLY` ani `can_place_trade=False`;
- NIE włączaj LIVE.

Zakończ pracę raportem i listą pozostałych blokad. Poczekaj na osobną akceptację przed Etapem 5.
