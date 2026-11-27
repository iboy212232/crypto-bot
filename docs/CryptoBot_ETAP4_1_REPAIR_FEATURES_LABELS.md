# CryptoBot — ETAP 4.1: Krytyczna naprawa Feature Engineering + Label Generation

**Priorytet: BLOCKER — nie używać obecnych features/labels do budowy datasetu ani treningu.**

## 0. Kontekst i cel

Audyt ZIP-a CryptoBot wykazał, że raport `HISTORICAL_DATA_STAGE4_REPORT.md` deklaruje gotową warstwę obliczeniową, ale implementacja `ml/ml_base/historical/features.py`, `labels.py` i `cli.py` zawiera jawne placeholdery i nie wykonuje wielu deklarowanych obliczeń.

Celem Etapu 4.1 jest naprawić rzeczywiste obliczenia i kontrakty. Nie wolno maskować problemów przez zmianę statusu na `VALID`, zwracanie stałych wartości ani osłabianie testów.

**Nie rozpoczynaj Etapu 5. Nie trenuj modeli. Nie buduj finalnego datasetu ML.**

## 1. Audyt — problemy wymagające naprawy

### 1.1 `features.py`

Audyt wykazał:

1. `_compute_token_age()` ustawia `age_secs = 0` zamiast obliczać różnicę między potwierdzonym czasem utworzenia/zdarzenia a `snapshot_time`.
2. `_compute_event_counts()` nie przyjmuje `snapshot_time`, nie wyznacza granic okna i liczy wszystkie zdarzenia tokena, również spoza okna. Przyszłe zdarzenia mogą wpływać na snapshot.
3. `compute_feature_snapshot()` nie filtruje wejściowych zdarzeń do chwili snapshotu przed obliczeniami.
4. Parsowanie okna w `event_count_*` wyciąga wyłącznie cyfry. Przykładowo `1m` i `1h` dają tę samą liczbę `1`; `5m`, `15m`, `6h`, `24h` są przekazywane jako liczba bez prawidłowej jednostki.
5. `_compute_completeness()` liczy `liczba eventów / liczba minut`, co nie mierzy kompletności pokrycia czasowego. Wynik może przekroczyć 100% i nie uwzględnia ciągłości ani manifestów/coverage źródła.
6. Cechy cenowe przy obecności dowolnego `usd_price` zwracają `value=None`, ale `quality=VALID`.
7. `buy_count_1m`, `sell_count_1m`, `time_since_first_observed`, `max_price_*`, `liquidity_*`, `active_pools_count`, `missing_intervals_1h` i inne zarejestrowane cechy nie mają rzeczywistych kalkulatorów i wpadają do ogólnej gałęzi „calculator not yet implemented”.
8. `unique_wallets_1h` i `hhi_1h` są placeholderami — muszą pozostać jawnie niedostępne, dopóki wejściowe dane walletów i reguły jakości nie pozwolą na poprawne obliczenie.
9. `source_event_watermark` używa `min(event_time)`, czyli najstarszego czasu, a nie poprawnego watermarku/odcięcia źródłowych danych. Nie wolno udawać, że to watermark.
10. Domyślne `snapshot_time` w batchu korzysta z ostatniego elementu listy `valid_times`, bez sortowania i walidacji.
11. `feature_snapshot_id` opiera się na wartościach, ale nie uwzględnia jawnie statusów jakości, braków i provenance. Przemyśl stabilną identyfikację tak, by zmiana istotnego wyniku/jakości nie kolidowała z poprzednim rekordem.
12. Walidacja `feature_names` tworzy `invalid_names`, ale nie zgłasza błędu; ponadto kalkulator iteruje po całym registry i tylko potem filtruje. Uporządkuj walidację i kontrakt.

### 1.2 `labels.py`

Audyt wykazał:

1. `has_required_data` jest ustawiane przez placeholder `has_required_data = has_required_data and True`; wymagane dane nie są faktycznie sprawdzane.
2. Dla dowolnej etykiety binarnej obecność choć jednego `usd_price` w `events` może dać `POSITIVE`. Kod nie porównuje ceny bazowej z cenami w przyszłym horyzoncie ani nie sprawdza progu +50%.
3. Etykiety ciągłe zwracają `label_def.positive_value` zamiast obliczonego `max_return`/drawdown. To może zwracać `None` albo stałą, ale raportować sukces.
4. Ta sama ogólna logika binarna jest używana dla różnych semantycznie etykiet, np. hit threshold, survival, inactivity i migration. Każda wymaga osobnego kalkulatora.
5. `_check_censorship()` używa `observation_end_time`, ale batch nie wyznacza wiarygodnego końca obserwacji. Gdy `observation_end_time` jest `None`, funkcja zwraca `False`, czyli brak informacji może zostać potraktowany jak pełna obserwacja.
6. `_compute_observation_end()` liczy ostatnie zdarzenie `<= snapshot_time`, a nie potwierdzony koniec przyszłego pokrycia horyzontu. Nie może być używane jako dowód obserwacji przyszłości.
7. Labeler otrzymuje wszystkie zdarzenia bez wyraźnego rozdzielenia danych historycznych do ustalenia ceny bazowej i danych przyszłych `(T, T+horizon]`.
8. `migration_observed_24h`, `survived_24h` i `inactivity_24h` nie mają własnej logiki opartej na potwierdzonych lifecycle edges i coverage.
9. Etykiety `max_return_*` i `drawdown_*` nie są obliczane z przyszłych punktów cenowych.
10. Weryfikacja kolejności hit target/stop musi bazować na uporządkowanych, wiarygodnych obserwacjach cenowych; przy braku rozstrzygającej kolejności wynik ma być `UNKNOWN`/`INSUFFICIENT_DATA`, nie pozytywny.

### 1.3 `cli.py`

Audyt wykazał:

1. `features --build` tylko wypisuje konfigurację. Nie wczytuje danych, nie wywołuje `compute_batch_feature_snapshots`, nie zapisuje snapshotów ani manifestu/checkpointu.
2. `labels --build` tylko wypisuje konfigurację. Nie wczytuje danych, nie wywołuje `generate_batch_labels`, nie zapisuje wyników ani manifestu/checkpointu.
3. `--from`, `--to`, `--max-mints`, `--max-records`, `--max-bytes` i `--resume` są odczytywane/wyświetlane, ale nie egzekwują zakresu ani limitów obliczeń.
4. `--dry-run` nie jest domyślnie włączony, mimo że komunikaty sugerują bezpieczny tryb preview. Ustaw bezpieczny, jednoznaczny kontrakt CLI.
5. `features --status` i `labels --status` odczytują ten sam ogólny `checkpoint.json`, a nie odrębne, wiarygodne statusy artefaktów feature/label.
6. Parser nie przyjmuje ścieżki wejściowej dla features/labels ani ścieżek output, więc deklarowany build nie ma źródła danych ani celu zapisu.
7. `features --plan` / `labels --plan` wypisują statyczne komunikaty; nie przedstawiają rzeczywistego planu opartego na danych i limitach. Mogą pozostać prostym planem, ale raport musi to jasno opisać.

### 1.4 Testy i raport

W izolowanej kopii ZIP uruchomiono:

- `python -m unittest ml.tests.test_historical_features ml.tests.test_historical_labels`
  - 28 testów, 2 błędy.
- `python -m unittest discover -s ml/tests -p 'test_historical*.py'`
  - 91 testów, 2 błędy i 1 failure.

Dwa błędy testów wynikają z użycia nieistniejącej metody `self.assertHasAttr()` w `test_historical_features.py` i `test_historical_labels.py`.

Jeden failure: `test_historical_verify.TestHistoricalVerify.test_verify_good` — `verify` zwraca kod 1. W logu widać `cannot access local variable 'json' where it is not associated with a value`; napraw zakres/import `json` w funkcji CLI.

Nie usuwaj testów ani nie zmieniaj oczekiwań po to, by uzyskać zielony wynik. Popraw testy na prawidłowe asercje (`hasattr` + `assertTrue` lub odpowiednik) i dodaj testy semantyczne, które wykrywają placeholdery.

## 2. Wymagany kontrakt czasu

Zaimplementuj wspólny, testowany helper do parsowania UTC i okien czasowych.

- Cechy dla snapshotu `T` używają wyłącznie zdarzeń z wiarygodnym `event_time` w `[T-window, T]`.
- Zdarzenia `event_time > T` nigdy nie mogą wpływać na cechy.
- Jeśli `observed_at` jest dostępne i wiadomo, że dane zaobserwowano dopiero po `T`, nie mogą wejść do point-in-time feature snapshotu.
- Zdarzenia z nieznanym/niepoprawnym czasem nie mogą być po cichu używane do obliczeń zależnych od czasu.
- Labeler używa osobno:
  - danych do ceny bazowej, dostępnych nie później niż `T`,
  - przyszłych obserwacji w `(T, T+horizon]`.
- Pełne pokrycie horyzontu musi wynikać z wiarygodnego coverage/manifestu źródła lub jawnego `observation_end_time` o udokumentowanej semantyce. Ostatni event nie jest automatycznie końcem pokrycia.
- Jeżeli nie da się potwierdzić kompletnego horyzontu, label musi być `CENSORED`, `UNKNOWN` lub `INSUFFICIENT_DATA` zgodnie z kontraktem. Nigdy automatycznie `NEGATIVE`.

Wszystkie timestampy muszą być timezone-aware i normalizowane do UTC. Nie porównuj ISO stringów leksykograficznie, jeśli formaty/offsety mogą się różnić.

## 3. Wymagane prawdziwe kalkulatory features

Zaimplementuj tylko te cechy, dla których istnieją poprawne dane wejściowe. Dla pozostałych zwracaj `null` + konkretny `missing_reason` i status `INSUFFICIENT_DATA`/`UNKNOWN`, nigdy `VALID`.

Minimum:

1. `token_age` — różnica `snapshot_time - confirmed_creation_time`; jeśli creation time nie jest potwierdzony, nie podszywaj się pod niego czasem pierwszego eventu.
2. `time_since_first_observed` — różnica snapshotu i najwcześniejszego wiarygodnego `observed_at` (lub jawnie zdefiniowanego pierwszego zaobserwowania).
3. `event_count_{1m,5m,15m,1h,6h,24h}` — prawdziwe granice czasowe i właściwe jednostki.
4. `buy_count_1m` / `sell_count_1m` — wyłącznie eventy `SWAP` z wiarygodnym `side`; transfery nie są swapami.
5. `price_change_*`, `max_price_*` — tylko z poprawnych, porównywalnych cen tego samego rynku/quote assetu i jawnej metody agregacji.
6. `completeness_*` — obliczana z rzeczywistego coverage/obserwowanych przedziałów, nie z liczby eventów podzielonej przez minuty. Jeśli źródło nie dostarcza coverage, status ma być `UNKNOWN`/`INSUFFICIENT_DATA`.
7. `liquidity_*`, `active_pools_count` — tylko z wiarygodnych zdarzeń pool/liquidity; nie interpoluj długich luk.
8. `unique_wallets_1h`, `hhi_1h` — tylko gdy są wiarygodne adresy i zdefiniowana populacja/miara; bez zgadywania właścicieli.
9. Każda cecha w registry musi mieć jawny stan implementacji: `IMPLEMENTED`, `SOURCE_BLOCKED` lub `NOT_IMPLEMENTED`. Nie pokazuj niezaimplementowanej cechy jako gotowej.

`overall_quality` nie może być `VALID`, jeśli jakakolwiek wymagana cecha zwraca `null` albo ma niezgodny status. Ustal i udokumentuj priorytet statusów, aby `PARTIAL`, `UNKNOWN`, `INSUFFICIENT_DATA` i `INVALID` nie były gubione.

## 4. Wymagane prawdziwe kalkulatory labels

Każdy label musi mieć osobny kalkulator albo jawnie zdefiniowaną, poprawną wspólną funkcję matematyczną.

1. `max_return_{1h,6h,24h}` — oblicz rzeczywisty maksymalny zwrot z ceny bazowej do przyszłych poprawnych punktów w horyzoncie.
2. `hit_+50pct_{1h,6h,24h}` — porównaj przyszłe ceny z ceną bazową i progiem +50%; sama obecność `usd_price` niczego nie dowodzi.
3. `drawdown_{6h,24h}` — oblicz drawdown z uporządkowanej ścieżki cenowej według jednoznacznej definicji.
4. `survived_24h` — wymaga jawnej definicji obserwowalności/aktywności oraz pełnego coverage. Nie utożsamiaj obserwowalności z brakiem eventu końcowego.
5. `inactivity_24h` — brak zdarzeń w pełnym oknie, ale tylko przy potwierdzonym coverage.
6. `migration_observed_24h` — potwierdzony lifecycle edge w przyszłym horyzoncie; nie wystarczy dowolny edge historyczny.
7. Label `censored` nie może być ogólną etykietą, która zastępuje statusy pozostałych labeli. Cenzurowanie jest statusem wyniku konkretnej definicji.
8. Dodaj do label output `feature_snapshot_id`/stabilne powiązanie ze snapshotem, `horizon`, `observation_end_time`, wersję definicji i provenance wejściowych przyszłych obserwacji.
9. Cena bazowa musi być wybrana z danych `<= T`, z zapisaniem market/pool, quote asset, timestampu i wieku ceny.
10. Nie mieszaj quote assetów ani pooli bez jawnej i przetestowanej reguły.
11. Jeśli cena bazowa lub przyszłe ceny są niewiarygodne/nieporównywalne, zwróć `INSUFFICIENT_DATA`/`UNKNOWN`.
12. Jeżeli pełny horyzont nie jest obserwowany, zwróć `CENSORED`, nawet gdy dotychczasowe dane nie osiągnęły progu.

## 5. CLI — implementacja, nie tylko komunikaty

Dodaj realne wejścia/wyjścia, dopasowane do istniejącej architektury. Przykładowy kontrakt (można zmienić nazwy po audycie istniejących wzorców):

- `features --build --input <normalized-events.json> --output <feature-snapshots.jsonl> --from <UTC> --to <UTC> ...`
- `labels --build --input <normalized-events.json> --feature-snapshots <snapshots.jsonl> --output <labels.jsonl> --from <UTC> --to <UTC> ...`

Wymagania:

- `--plan` nie zapisuje niczego i pokazuje realne liczby/limity, jeśli input jest wskazany.
- `--build` musi faktycznie wykonać kalkulatory i atomowo zapisać wyniki.
- `--dry-run` ma bezpieczny, jawny default; operacja zapisująca wymaga świadomego przełączenia.
- Egzekwuj `max_mints`, `max_records`, `max_bytes`, zakres czasu i `resume`; testuj przekroczenie limitów.
- Użyj checkpointów/manifests z istniejącego historycznego pipeline'u, ale nie mieszaj checkpointu importera z checkpointem features/labels bez odrębnego namespace.
- Weryfikuj checksumy i spójność zapisu.
- Nie deklaruj „checkpointing enabled”, jeśli komenda niczego nie zapisuje/wznawia.
- CLI pozostaje offline; nie dodawaj połączeń sieciowych.

## 6. Testy regresyjne i semantyczne

Dodaj co najmniej 35 testów semantycznych dla faktycznych obliczeń (nie tylko sprawdzanie, że funkcja istnieje).

Obowiązkowe:

1. token_age = rzeczywista różnica czasu, a nie zero.
2. token_age nie korzysta z eventu po snapshot_time.
3. time_since_first_observed poprawnie wykorzystuje observed_at.
4. event_count_1m nie liczy eventu sprzed 1m.
5. event_count_1h nie jest tym samym co event_count_1m.
6. poprawne granice `[T-window, T]`.
7. zdarzenie przyszłe nie zmienia żadnej cechy snapshotu.
8. event z nieznanym czasem nie jest używany.
9. completeness nie jest liczbą eventów/minuty i nie przekracza 100%.
10. bez coverage completeness jest UNKNOWN/INSUFFICIENT, a nie wymyślona.
11. price_change oblicza poprawny procent na dwóch porównywalnych punktach.
12. price_change nie zwraca null ze statusem VALID.
13. max_price faktycznie zwraca maksimum.
14. brak ceny bazowej blokuje feature/label zależny od ceny.
15. ceny z różnych quote assetów nie są mieszane.
16. transfer nie zwiększa buy_count/sell_count.
17. buy/sell wymaga wiarygodnego side.
18. płynność wymaga prawdziwych danych pool/liquidity.
19. HHI jest poprawnie liczony dla znanej populacji i wag.
20. każda niezaimplementowana cecha ma status jawnie niegotowy.
21. label +50% jest POSITIVE tylko po rzeczywistym osiągnięciu progu.
22. label +50% jest NEGATIVE tylko przy pełnym coverage horyzontu i braku osiągnięcia progu.
23. brak pełnego coverage daje CENSORED.
24. brak observation_end_time/coverage nie oznacza pełnej obserwacji.
25. max_return oblicza faktyczny zwrot, a nie positive_value.
26. drawdown oblicza faktyczny drawdown.
27. survival nie jest ogólną regułą „dowolna cena istnieje”.
28. inactivity wymaga pełnego coverage.
29. migration wymaga edge w przyszłym horyzoncie.
30. historyczny edge sprzed snapshotu nie daje pozytywnego migration label.
31. labeler rozdziela dane bazowe `<=T` i przyszłe `(T,T+horizon]`.
32. kolejność target/stop jest poprawna.
33. konflikt market/quote powoduje status UNKNOWN/INSUFFICIENT.
34. label output wiąże się z właściwym feature_snapshot_id.
35. wersje definicji wpływają na identyfikację wyników.
36. batch i pojedynczy kalkulator dają zgodne wyniki.
37. CLI build faktycznie zapisuje wynik i manifest.
38. CLI dry-run nie zapisuje artefaktów.
39. limity CLI są egzekwowane, nie tylko drukowane.
40. resume daje ten sam rezultat co pełne obliczenie.

Napraw `assertHasAttr` w testach. Napraw błąd `json` w `verify`. Uruchom testy historyczne, ML i runtime; podaj dokładne komendy, liczbę testów, błędów i skipped. Nie ograniczaj się do nowych testów.

## 7. Bezpieczeństwo i granice

- Nie modyfikuj `dex_bot.py`, strategii, selektora strategii, Portfolio Allocator, execution, risk engine ani GUI tradingowego.
- Nie zmieniaj PAPER/SHADOW/LIVE i `can_place_trade=False`.
- Nie trenuj modelu, nie uruchamiaj backtestu, nie wykonuj live smoke testu ani masowego importu.
- Nie dodawaj płatnych API ani kluczy.
- Wszystko pozostaje `RESEARCH_ONLY`.
- Nie odczytuj, nie kopiuj i nie wypisuj sekretów z `.env` ani backupów `.env`. ZIP zawiera pliki `.env` i backupy — usuń je z przyszłych paczek. Jeśli którykolwiek zawierał prawdziwe aktywne sekrety i paczka była udostępniana poza zaufanym środowiskiem, użytkownik powinien rozważyć ich rotację. Nie zapisuj wartości sekretów w raporcie.

## 8. Raport końcowy

Utwórz `docs/reports/HISTORICAL_DATA_STAGE4_1_REPAIR_REPORT.md` zawierający:

1. Status `DONE` / `PARTIAL` / `BLOCKED`.
2. Każdy znaleziony placeholder i sposób naprawy.
3. Feature registry z rozróżnieniem `IMPLEMENTED`, `SOURCE_BLOCKED`, `NOT_IMPLEMENTED`.
4. Label registry z faktyczną semantyką, horyzontem i cenzurowaniem.
5. Dokładne reguły czasu i leakage.
6. Przykłady policzone ręcznie i porównane z outputem testów.
7. CLI input/output i potwierdzenie, że build rzeczywiście wykonuje obliczenia.
8. Dokładne komendy testowe oraz wyniki.
9. Potwierdzenie braku zmian trading runtime/LIVE i braku sieci.
10. Ograniczenia źródłowe i lista cech/labeli nadal niedostępnych.

**Kryterium zakończenia:** nie uznawaj etapu za DONE, jeśli choć jeden kalkulator zwraca placeholder, cecha z `null` ma `VALID`, label pozytywny powstaje bez sprawdzenia semantycznego warunku, horyzont bez coverage jest uznawany za kompletny albo CLI build tylko wypisuje komunikaty.

Po zakończeniu zatrzymaj się. Nie rozpoczynaj Etapu 5.
