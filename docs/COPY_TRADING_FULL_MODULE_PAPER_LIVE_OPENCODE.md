# CryptoBot --- Copy Trading Full Module (Paper + Live)

**Typ dokumentu:** specyfikacja audytu, architektury i implementacji dla
OpenCode\
**Wersja:** 1.0\
**Data:** 2026-11-26\
**Repozytorium referencyjne:** `<repo>`\
**Cel:** doprowadzić istniejący Copy Trading do kompletnego modułu
obsługującego Paper i Live, z wyceną swapów przez Jupiter, bez tworzenia
drugiego silnika i bez obchodzenia istniejących zabezpieczeń.

------------------------------------------------------------------------

## 0. Instrukcja nadrzędna dla OpenCode

Zrealizuj tę specyfikację w istniejącym repozytorium CryptoBot. To jest
zadanie implementacyjne, ale **nie wykonuj jednego dużego,
niekontrolowanego patcha**. Najpierw zbadaj aktualny kod, następnie
wdrażaj etapy po kolei, z testami, raportem i bramką akceptacyjną po
każdym etapie.

### Oczekiwany rezultat

Jeden kompletny Copy Trading Engine z dwoma adapterami wykonania:

-   **PAPER** --- symulowane wykonanie oparte o rzeczywiste, aktualne
    kwotowania Jupiter i jawny model kosztów.
-   **LIVE** --- rzeczywiste wykonanie swapów Solana przez Jupiter, z
    podpisywaniem transakcji przez odizolowany komponent wykonawczy,
    pełnym uzgadnianiem stanu i twardymi kontrolami ryzyka.

Oba tryby korzystają ze wspólnej logiki obserwacji portfeli, wykrywania
zdarzeń, normalizacji transakcji, decyzji kopiowania, sizingu,
zarządzania pozycjami, audytu i risk management. Różni je wyłącznie
adapter wykonania i źródło prawdy o fillach.

**Nie buduj drugiego Copy Trading Engine.** Najpierw znajdź i rozszerz
istniejący moduł.

### Zasady nadrzędne --- obowiązkowe

1.  Zachowaj istniejący trading engine, strategie, Risk Engine,
    Portfolio Allocator, ML, shadow learning, token safety i aktualne
    rozdzielenie PAPER/LIVE. Rozszerzaj, nie duplikuj.
2.  Risk Engine pozostaje nadrzędny. Copy Trading, wallet score, ML ani
    AI nie mogą autoryzować transakcji ani podnosić limitów ryzyka.
3.  Nie zmieniaj `RESEARCH_ONLY` ani `can_place_trade=False` w
    Predictive Intelligence. ML pozostaje poza autoryzacją wykonania.
4.  Domyślny tryb pozostaje PAPER. LIVE ma być domyślnie wyłączony i nie
    może aktywować się automatycznie.
5.  Nie wykonuj prawdziwych transakcji, swapów, podpisywania ani
    transferów podczas implementacji i testów. Live ma zostać
    przygotowany architektonicznie, przetestowany na mockach i
    zablokowany przed realnym wykonaniem do czasu osobnej zgody
    użytkownika.
6.  Nie wymagaj płatnych API, prywatnego RPC ani X API. Preferuj
    publiczne źródła i publiczny dostęp bez klucza. Nie zakładaj, że
    darmowy klucz API jest dozwolony --- nie dodawaj nowego klucza bez
    osobnej zgody.
7.  Nie zapisuj sekretów, seed phrase, kluczy prywatnych, tokenów ani
    nagłówków autoryzacyjnych w `.env`, repozytorium, logach, testach
    lub raportach. Nie odczytuj i nie wypisuj zawartości `.env`.
8.  Nie twórz ani nie modyfikuj portfela. Nie generuj seed phrase. Nie
    implementuj własnego magazynu kluczy.
9.  Nie osłabiaj fail-closed. Brak danych, nieznany status, timeout,
    nieświeża wycena lub awaria providera oznaczają brak kopiowania /
    blokadę, nigdy zgodę.
10. Nie kasuj ani nie resetuj baz SQLite, CSV, plików stanu ani danych
    użytkownika.
11. Migracje baz mają być addytywne, kompatybilne wstecz i odwracalne, o
    ile architektura na to pozwala.
12. Nie zmieniaj niepowiązanych strategii, ML, historycznego pipeline'u
    ani innych etapów roadmapu.
13. Nie nadpisuj niezacommitowanych zmian użytkownika. Nie wykonuj
    `reset --hard`, `clean`, stash ani force-push.
14. Nie twierdź, że funkcja działa, bo istnieje plik. Potwierdź pełną
    ścieżkę wywołań testami.
15. Nie przechodź dalej po niezaliczonej bramce etapu. Zatrzymaj się,
    opisz blokadę i pokaż wyniki.

------------------------------------------------------------------------

## 1. Kontekst projektu --- wskazówki, nie zastępstwo audytu

W poprzednich pracach nad CryptoBot ustalono:

-   Repozytorium robocze: `<repo>`.
-   Ostatni znany kontekst audytu historycznego wskazywał HEAD
    `8720646f607480398da1becb7f6a935413e3034d`; **to nie jest gwarancja
    aktualnego HEAD**.
-   Predictive Intelligence zostało wdrożone jako `RESEARCH_ONLY`,
    `can_place_trade=False`; nie może sterować egzekucją.
-   Projekt ma istniejący Risk Engine i rozdzielenie PAPER/LIVE ---
    trzeba odnaleźć ich aktualne implementacje i kontrakty.
-   Wcześniejszy roadmap wymieniał m.in. `dex_bot.py`,
    `jupiter_exec.py`, `live_check.py`, `memory.py`, `gmgn.py`, ale
    nazwy i odpowiedzialności mogły się zmienić. Nie zakładaj, że te
    pliki nadal istnieją ani że są właściwym miejscem integracji.
-   W poprzednim przeglądzie Copy Trading wskazano ryzyka dotyczące
    snapshotów i fałszywego wykrywania BUY po restarcie. To hipotezy do
    ponownego potwierdzenia na aktualnym kodzie, nie gotowy werdykt.
-   Użytkownik wymaga korzystania z publicznych źródeł; nie zakładaj
    płatnych usług, prywatnego RPC ani X API.

**Przed zmianami ustal aktualny stan repozytorium, a wszystkie wnioski
oprzyj na bieżącym kodzie i testach.**

------------------------------------------------------------------------

## 2. Etap 0 --- baseline i audyt istniejącego Copy Trading

### 2.1 Bezpieczny start

Wykonaj i zapisz:

``` bash
git status --short --branch
git rev-parse HEAD
git log -1 --oneline
```

Nie pokazuj zawartości `.env` ani sekretów. Ustal, czy są lokalne zmiany
i nie dotykaj ich.

Uruchom istniejące testy bazowe zgodnie z dokumentacją projektu. Zapisz:

-   komendy;
-   liczbę testów;
-   pass/fail/skip;
-   błędy istniejące przed zmianami;
-   czas wykonania;
-   wymagania środowiskowe.

Nie kopiuj aktywnej bazy ani sekretów do repozytorium. Do testów używaj
izolowanej bazy tymczasowej.

### 2.2 Prześledź obecny przepływ end-to-end

Zidentyfikuj i udokumentuj rzeczywiste ścieżki:

1.  konfiguracja i rejestracja obserwowanych walletów;
2.  pobieranie aktywności on-chain;
3.  wykrywanie transakcji;
4.  pobieranie szczegółów transakcji i statusu finalizacji;
5.  odczyt zmian sald tokenów / SOL;
6.  normalizacja swapu do BUY / SELL / REDUCE / CLOSE / UNKNOWN;
7.  deduplikacja i checkpointy;
8.  wycena tokena i kwotowanie swapu;
9.  decyzja, czy kopiować;
10. sizing i autoryzacja Risk Engine;
11. PAPER execution;
12. LIVE execution --- obecna ścieżka, jeśli istnieje;
13. zarządzanie pozycją i wyjściem;
14. zapis PnL, kosztów i audytu;
15. restart/recovery i reconciliation;
16. prezentacja w GUI/API.

Dla każdego kroku wskaż plik, klasę/funkcję, model danych, testy i
rzeczywisty caller. Nie wymyślaj ścieżek.

### 2.3 Zweryfikuj wcześniejsze ryzyka

W szczególności sprawdź:

-   czy pierwszy snapshot portfela jest traktowany jako stan początkowy,
    a nie seria nowych zakupów;
-   czy restart procesu nie generuje ponownie starych zdarzeń;
-   czy checkpoint jest zapisany atomowo po prawidłowym przetworzeniu;
-   czy deduplikacja działa dla
    `signature + wallet + instruction/event index` lub równoważnego
    stabilnego klucza;
-   czy partial BUY/SELL jest prawidłowo rozpoznawany;
-   czy swap SOL ↔ token nie jest mylony z transferem;
-   czy transfer między własnymi kontami nie jest uznawany za
    zakup/sprzedaż;
-   czy transakcje nieudane/niezfinalizowane są odrzucane;
-   czy brak danych o token balance delta daje UNKNOWN, a nie zgadywany
    sygnał;
-   czy zdarzenia są sortowane i przetwarzane idempotentnie;
-   czy istnieje ochrona przed kopiowaniem zdarzeń starszych niż
    dopuszczalne okno.

### 2.4 Wynik Etapu 0

Utwórz `docs/reports/COPY_TRADING_BASELINE_AUDIT.md` z:

-   HEAD i statusem repo przed zmianami;
-   diagramem aktualnego przepływu;
-   listą istniejących komponentów do ponownego użycia;
-   lukami i błędami potwierdzonymi testami;
-   listą plików planowanych do zmiany;
-   ryzykami migracji i kompatybilności;
-   baseline testów;
-   listą rzeczy, których nie należy przebudowywać.

**Bramka:** nie rozpoczynaj implementacji, dopóki nie wiadomo, gdzie
naprawdę przebiega obecny flow i które komponenty są właścicielami
stanu, ryzyka i wykonania.

------------------------------------------------------------------------

## 3. Docelowa architektura

Docelowy przepływ:

``` text
Tracked Wallets
      |
      v
Public Chain Data Adapter
      |
      v
Transaction Discovery + Finality Check
      |
      v
Transaction Normalizer
      |
      v
Durable Event Store + Idempotency
      |
      v
Wallet / Token / Swap Context
      |
      v
Jupiter Valuation & Quote Adapter
      |
      v
Copy Decision Engine
      |
      v
Position Sizing Proposal
      |
      v
Existing Central Risk Engine (final authority)
      |
      +------------------------------+
      |                              |
      v                              v
Paper Execution Adapter       Live Execution Adapter
      |                              |
      v                              v
Simulated Fill Ledger         Signed Swap Lifecycle
      |                              |
      +---------------+--------------+
                      |
                      v
             Position Manager
                      |
                      v
          Reconciliation + PnL Ledger
                      |
                      v
                Audit / GUI
```

### 3.1 Własność odpowiedzialności

-   **Wallet Watcher:** odkrywa zdarzenia, nie podejmuje decyzji
    handlowych.
-   **Normalizer:** interpretuje transakcję na podstawie faktycznych
    zmian sald i instrukcji; nie zgaduje.
-   **Event Store:** zapewnia trwałość, deduplikację i recovery.
-   **Jupiter Adapter:** dostarcza cenę/quote, route, koszty i świeżość
    danych; nie autoryzuje handlu.
-   **Copy Decision Engine:** ocenia, czy zdarzenie kwalifikuje się do
    kopiowania.
-   **Sizing:** przygotowuje propozycję wielkości; nie może ominąć
    limitów.
-   **Risk Engine:** jedyny komponent autoryzujący ryzyko i ekspozycję.
-   **Execution Adapter:** wykonuje zatwierdzony intent w wybranym
    trybie.
-   **Position Manager:** zarządza pozycjami i zleceniami wyjścia.
-   **Reconciliation:** porównuje oczekiwany stan z rzeczywistym stanem
    portfela / ledgerem.
-   **GUI:** pokazuje status, dane i powody decyzji; nie może obchodzić
    backendowych zabezpieczeń.

Nie twórz nowych komponentów, jeśli istniejące moduły pełnią już te role
i mają odpowiednie kontrakty. Jeśli odpowiedzialności są rozproszone,
zaproponuj najmniejszy bezpieczny refactor.

------------------------------------------------------------------------

## 4. Model zdarzeń i odporność na restart

### 4.1 Kanoniczny event

Zaprojektuj lub rozszerz kanoniczny model, który co najmniej
przechowuje:

-   `event_id` --- stabilny, deterministyczny identyfikator;
-   `source_wallet`;
-   `signature`;
-   `slot` / block context, jeśli dostępne;
-   `event_index` / instruction index, jeśli dostępne;
-   `block_time`;
-   `observed_at`;
-   `finality_status`;
-   `event_type`: `BUY`, `SELL`, `REDUCE`, `CLOSE`, `TRANSFER`, `LP`,
    `UNKNOWN`;
-   `input_mint`, `output_mint`;
-   `input_amount_raw`, `output_amount_raw`;
-   decimals i źródło decimals;
-   token balance deltas przed/po, jeśli dostępne;
-   SOL balance delta;
-   `source`, `provenance`, `data_quality`;
-   `normalizer_version`;
-   `processing_status`;
-   `reason_codes`.

Pola, których nie da się wiarygodnie ustalić, pozostają
nullable/UNKNOWN. Nie wstawiaj domyślnych wartości, które zmieniają
znaczenie zdarzenia.

### 4.2 Snapshot i checkpoint

-   Pierwsze uruchomienie dla nowego walleta tworzy baseline snapshot.
    Nie generuje historycznych sygnałów kopiowania, chyba że użytkownik
    jawnie włączy backfill z osobnym limitem wieku.
-   Snapshot musi być wersjonowany i przechowywać timestamp / slot /
    zakres pokrycia.
-   Po restarcie proces wznawia się od trwałego checkpointu.
-   Event może zostać przetworzony wielokrotnie, ale efekt biznesowy
    musi być idempotentny.
-   Zapis eventu, decyzji i checkpointu powinien mieć bezpieczną
    kolejność/atomowość.
-   Nie przesuwaj checkpointu za nieprzetworzone lub niepotwierdzone
    zdarzenia.
-   Ustal jawne zachowanie przy przerwie w danych: `GAP`,
    `SOURCE_BLOCKED` lub `UNKNOWN`; nie udawaj ciągłości.
-   Dodaj testy restartu, crasha pomiędzy zapisem eventu a checkpointem
    i ponownego dostarczenia tej samej transakcji.

### 4.3 Finality i kolejność

-   Do decyzji kopiowania kwalifikuj wyłącznie transakcje o wymaganym,
    jawnie potwierdzonym statusie finality.
-   Nie kopiuj pending, failed, dropped ani nieznanych statusów.
-   Zdefiniuj kolejność na podstawie slotu/czasu i stabilnego indeksu
    zdarzenia.
-   Zdarzenia spóźnione zapisuj do audytu; nie kopiuj ich automatycznie.
-   Dodaj `max_event_age_seconds` jako konfigurowalny limit z bezpieczną
    wartością domyślną.
-   Nie kopiuj zdarzenia, jeśli timestamp jest niewiarygodny lub zbyt
    stary.

------------------------------------------------------------------------

## 5. Wallet Intelligence i reguły kopiowania

### 5.1 Konfiguracja walleta

Każdy obserwowany wallet powinien mieć:

-   publiczny adres;
-   status `ACTIVE`, `PAUSED`, `DISABLED`;
-   tag/nazwę użytkownika;
-   datę dodania;
-   źródło/uzasadnienie dodania;
-   tryb kopiowania;
-   sizing policy;
-   limity per-wallet;
-   minimalny sample size wymagany dla oceny reputacji;
-   score i confidence, jeśli są dostępne;
-   ostatnią aktywność i status źródła;
-   wersję konfiguracji.

Nie przechowuj prywatnych kluczy obserwowanych portfeli.

### 5.2 Ocena portfela

Wykorzystuj wyłącznie dane rzeczywiście zebrane i oznaczone provenance.
Rozdziel:

-   liczbę obserwacji;
-   liczbę zamkniętych, wiarygodnie rozliczonych pozycji;
-   win rate;
-   średni i medianowy net return;
-   profit factor, jeśli próba jest wystarczająca;
-   drawdown;
-   średni czas utrzymania;
-   wyniki według reżimu rynku;
-   jakość i kompletność danych;
-   próbę statystyczną i confidence.

Mała próba nie może dawać wysokiej pewności. Nie oceniaj walleta na
podstawie samego unrealized PnL lub niezakończonych pozycji. Nie
zakładaj, że wyniki portfela źródłowego będą powtarzalne dla kopii z
opóźnieniem i inną wielkością pozycji.

### 5.3 Typy zdarzeń

-   **BUY:** źródłowy wallet zwiększył saldo tokena w wyniku
    rozpoznanego swapu.
-   **SELL/REDUCE:** źródłowy wallet zmniejszył saldo tokena w wyniku
    rozpoznanego swapu.
-   **CLOSE:** pozycja źródłowa została zamknięta według wiarygodnych
    balance deltas.
-   **TRANSFER:** zwykły transfer; domyślnie nie kopiuj.
-   **LP / staking / bridge / claim:** nie traktuj jako swapu.
-   **UNKNOWN:** nie kopiuj; zachowaj reason code.

Nie zakładaj, że każda transakcja z tokenem jest BUY/SELL.

### 5.4 Decyzja kopiowania

Obsługuj co najmniej:

-   `COPY_BUY`;
-   `COPY_SELL`;
-   `COPY_PARTIAL_SELL`;
-   `IGNORE`;
-   `WAIT_FOR_DATA`;
-   `REJECT_RISK`;
-   `REJECT_STALE`;
-   `REJECT_UNSUPPORTED_EVENT`.

Każda decyzja ma mieć `decision_id`, event reference, timestamp, wersję
reguł, input snapshot, wynik Risk Engine i listę reason codes.

------------------------------------------------------------------------

## 6. Jupiter --- wycena i quote

### 6.1 Integracja

Zbuduj osobny adapter do aktualnego oficjalnego API Jupiter. Przed
implementacją sprawdź aktualną dokumentację i endpointy. Nie kopiuj
nieaktualnych przykładów z blogów.

Punktem wyjścia dla Swap API V2 jest:

-   Base URL: `https://api.jup.ag/swap/v2`
-   `GET /order` bez parametru `taker` --- quote-only, bez budowania
    transakcji.
-   `GET /order` z `taker` --- zamówienie z transakcją do podpisania;
    wyłącznie ścieżka Live.
-   `POST /execute` --- wykonanie podpisanej transakcji z odpowiednim
    `requestId`.

Oficjalne dokumenty: - https://developers.jup.ag/docs/swap -
https://developers.jup.ag/docs/swap/order-and-execute -
https://developers.jup.ag/docs/api-reference/swap/order -
https://developers.jup.ag/docs/api-reference/swap/execute -
https://developers.jup.ag/docs/portal/rate-limits

Dokumentacja opisywała keyless access dla części zapytań Swap API z
limitem 0.5 RPS. Zweryfikuj aktualny limit i dostępność każdego
endpointu przed przyjęciem założeń. Nie zakładaj, że Price API V3 ma
identyczne warunki dostępu. **Nie dodawaj nowego API key ani płatnego
planu.** Jeśli endpoint wymaga klucza, nie obchodź tego --- użyj
dopuszczonego quote-only endpointu bez klucza, istniejącego źródła lub
oznacz funkcję jako zablokowaną i opisz to w raporcie.

### 6.2 Quote-only --- wymagania

W PAPER i przy podglądzie wyceny:

-   nie podawaj `taker`, jeśli celem jest wyłącznie quote;
-   nie podpisuj ani nie wysyłaj transakcji;
-   przechowuj `inputMint`, `outputMint`, `amount` w jednostkach raw,
    `outAmount`, route, fee fields, price impact jeśli dostępne, czas
    odpowiedzi i timestamp wyceny;
-   zachowaj surowy response w formie bezpiecznej do audytu (bez
    sekretów);
-   rozróżnij brak route, brak płynności, timeout, rate limit i błąd
    providera;
-   quote jest estymacją, a nie gwarancją fillu;
-   quote musi być powiązany z dokładną ilością wejściową i parą
    tokenów;
-   nie używaj wyłącznie token USD price do estymacji realizowalnej
    wartości dużego zlecenia.

### 6.3 Wycena pozycji

Dla pozycji tokenowej rozróżnij:

1.  **Mark/reference price** --- orientacyjna cena jednostkowa.
2.  **Executable exit quote** --- ile realnie można otrzymać za sprzedaż
    konkretnej ilości tokena do wybranego assetu (np. SOL/USDC), według
    aktualnej trasy.
3.  **Realized fill** --- wynik rzeczywistego wykonania, tylko w Live.

Wartość pozycji do oceny ryzyka powinna preferować executable exit
quote, jeśli jest dostępny i świeży. Jeśli nie ma quote, nie udawaj, że
mark price jest gwarantowaną wartością wyjścia.

### 6.4 Świeżość, cache i rate limits

-   Zapisuj `quoted_at`, `provider_timestamp` (jeśli zwracany),
    `quote_age_ms`, `provider`, `route`.
-   Ustal maksymalny wiek quote osobno dla wejścia i wyjścia.
-   Użyj cache per `inputMint/outputMint/amount` z krótkim TTL, bez
    ponownego używania quote dla innej ilości.
-   Dodaj bounded concurrency, request coalescing i centralny rate
    limiter.
-   Dla keyless 0.5 RPS planuj pracę tak, aby nie przekraczać limitu;
    nie próbuj obchodzić limitów przez rotację IP lub wiele źródeł.
-   429, 5xx, timeout, invalid response i stale quote prowadzą do
    `WAIT/REJECT`, a nie do fallbacku na niezweryfikowaną cenę.
-   Provider outage ma powodować `RESTRICTED` dla nowych wejść;
    istniejące pozycje pozostają monitorowane przez dostępne,
    zweryfikowane źródła i jasno oznaczone jako degraded.

### 6.5 Dane rynkowe i bezpieczeństwo tokena

-   Sprawdź mint, decimals i identyfikację tokena.
-   Nie uznawaj samego istnienia quote za dowód bezpieczeństwa tokena.
-   Zachowaj obecne token safety/RugCheck i jego fail-closed.
-   Zablokuj tokeny z niezgodnym mintem, nieznanymi decimals, brakiem
    danych krytycznych lub nieobsługiwanym route.
-   Nie traktuj `price impact` jako jedynego wskaźnika płynności.
-   Dla memecoinów uwzględnij możliwość braku route, skrajnego slippage,
    honeypot-like behavior, freeze/mint authority i braku realnej
    możliwości wyjścia.

------------------------------------------------------------------------

## 7. Copy sizing i zarządzanie pozycją

### 7.1 Polityki sizingu

Zaprojektuj wspierane polityki (jeśli nie istnieją):

-   `FIXED_AMOUNT`;
-   `SOURCE_RATIO` --- kopia jako określona część wielkości transakcji
    źródłowej;
-   `PORTFOLIO_PERCENT` --- określony procent kapitału Copy Trading;
-   `RISK_BASED` --- propozycja sizingu zależna od ryzyka i płynności.

Każda polityka ma podlegać limitom globalnym i per-wallet. Sizing ma
uwzględniać:

-   dostępne saldo;
-   rezerwę SOL na opłaty;
-   max position;
-   max token exposure;
-   max wallet exposure;
-   max total copy exposure;
-   max number of open copy positions;
-   liquidity/exit quote;
-   price impact i slippage;
-   istniejące pozycje w tym samym mint;
-   korelację/koncentrację, jeśli Risk Engine ją obsługuje;
-   opłaty i niepewność danych.

Nie kopiuj automatycznie wartości USD z transakcji źródłowej 1:1. Wallet
źródłowy i bot mają różny kapitał, opóźnienie i warunki wykonania.

### 7.2 Kopiowanie SELL

SELL musi być oparte na faktycznej pozycji Copy Trading, nie na ślepym
kopiowaniu nominalnej kwoty źródła.

-   Ustal, jaki procent pozycji źródłowej został sprzedany, tylko jeśli
    dane źródłowe pozwalają to wiarygodnie obliczyć.
-   Zastosuj ten procent do odpowiadającej pozycji kopii, ograniczony
    dostępnym saldem.
-   Obsłuż częściowe wyjścia, pełne zamknięcia i zaokrąglenia raw units.
-   Nie pozwól sprzedać więcej tokenów, niż bot posiada.
-   Jeśli nie da się wyznaczyć proporcji, `WAIT/IGNORE` z powodem, nie
    zgadywanie.
-   Jeśli quote wyjścia jest niedostępny, oznacz pozycję jako
    `EXIT_BLOCKED`/`DEGRADED` i eskaluj alert; nie fikcyjnie zamykaj
    pozycji.

### 7.3 Position lifecycle

Zdefiniuj jawne stany, np.:

`PROPOSED → RISK_APPROVED → QUOTED → SUBMITTED → CONFIRMED → OPEN → PARTIALLY_CLOSED → CLOSED`

oraz ścieżki:

`REJECTED`, `FAILED`, `EXPIRED`, `UNKNOWN`, `RECONCILIATION_REQUIRED`,
`EXIT_BLOCKED`.

Nie wymuszaj nazw, jeśli projekt ma już spójny state machine ---
rozszerz istniejący.

------------------------------------------------------------------------

## 8. Paper Execution --- realistyczna symulacja

Paper ma korzystać z prawdziwych quote'ów Jupiter, ale nigdy nie wysyłać
transakcji.

### 8.1 Wymagania

-   wejście/wyjście oparte na quote dla dokładnej ilości;
-   model opóźnienia między wykryciem transakcji źródłowej a quote;
-   model dodatkowego opóźnienia wykonania;
-   jawny slippage haircut / adverse execution model;
-   fees i inne koszty, jeśli da się je ustalić;
-   brak fillu, jeśli quote nie istnieje lub jest nieświeży;
-   brak fikcyjnego fillu po cenie mark;
-   partial fill tylko wtedy, gdy model jest jawny i testowany; w
    przeciwnym razie użyj konserwatywnego modelu pełnego fillu albo
    braku fillu, nie udawaj częściowej realizacji;
-   osobny ledger Paper, niezależny od Live;
-   PnL netto po kosztach;
-   przechowywanie quote i założeń symulacji przy każdej pozycji.

### 8.2 Rozdzielenie prawdy

Oznaczaj dane jako `PAPER_SIMULATED`, `LIVE_CONFIRMED`, `LIVE_PENDING`,
`UNKNOWN`. Nie łącz wyników Paper i Live w jeden win rate bez jawnego
rozdzielenia.

Paper nie może zmieniać salda prawdziwego walleta ani wywoływać kodu
podpisującego.

------------------------------------------------------------------------

## 9. Live Execution --- kompletny adapter, ale zablokowany do osobnej aktywacji

### 9.1 Zasady

Przygotuj pełny kontrakt i adapter Live, lecz na etapie tej
implementacji nie wykonuj prawdziwych transakcji i nie aktywuj go.

Live flow:

1.  Copy Decision Engine tworzy intent.
2.  Risk Engine zatwierdza intent i sizing.
3.  Live adapter pobiera świeży Jupiter `/order` z `taker` dopiero po
    autoryzacji.
4.  Walidator sprawdza minty, ilości, route, quote age, price impact,
    slippage, fees, rent/priority cost jeśli dostępne, destination
    wallet i transaction constraints.
5.  Izolowany signer podpisuje tylko transakcję odpowiadającą
    zatwierdzonemu intentowi.
6.  Transakcja jest wysyłana zgodnie z oficjalnym kontraktem Jupiter
    `/execute` albo zatwierdzoną ścieżką wykonania.
7.  Monitor statusu potwierdza wynik.
8.  Reconciliation porównuje signature, balance deltas i rzeczywisty
    fill.
9.  PnL/fees/slippage zapisuje się na podstawie rzeczywistych danych, a
    nie quote.

### 9.2 Klucze i podpisywanie

-   Nie zapisuj private key ani seed phrase w `.env`, plikach repo,
    SQLite, logach ani raportach.
-   Nie implementuj własnego key vault.
-   Najpierw zinwentaryzuj istniejący mechanizm signing w projekcie.
    Jeśli nie istnieje bezpieczny mechanizm, pozostaw Live execution
    adapter z interfejsem i mockiem, a real signing oznacz
    `BLOCKED_PENDING_KEY_MANAGEMENT`.
-   Docelowy signer musi być oddzielony od ML, AI, wallet watcher i GUI.
-   Signer przyjmuje wyłącznie risk-approved, świeży, zweryfikowany
    order i nie może podpisywać dowolnego payloadu.
-   Nie udostępniaj seed/private key procesowi GUI ani warstwie API.
-   Wymagaj jawnego potwierdzenia użytkownika i niezależnego
    przełącznika Live.
-   Nigdy nie przełączaj Paper → Live automatycznie.

### 9.3 Ochrona przed błędami transakcji

-   Idempotency key dla każdego intent/order.
-   Nie ponawiaj transakcji po timeout bez sprawdzenia signature/request
    status i salda.
-   Timeout nie oznacza, że transakcja nie została wykonana.
-   Obsłuż `SUBMITTED`, `CONFIRMED`, `FINALIZED`, `FAILED`, `EXPIRED`,
    `UNKNOWN`.
-   Obsłuż reorg/niejednoznaczność zgodnie z finality kontraktem źródła.
-   Nie wykonuj duplikatu BUY/SELL przy ponownym uruchomieniu.
-   Zapisuj signature, requestId, quote snapshot, route, input/output
    amount, fee, actual fill i status.
-   Po niejednoznacznym wyniku zatrzymaj nowe zlecenia dla danego
    intentu i wykonaj reconciliation.
-   Kill switch blokuje nowe wejścia natychmiast. Obsługa istniejących
    pozycji musi być oddzielna i zgodna z regułami awaryjnymi.

### 9.4 Live gates

Live ma być domyślnie zablokowany, dopóki wszystkie warunki nie są
spełnione:

-   jawne `LIVE_ENABLED=false` jako default;
-   jawna ręczna aktywacja przez użytkownika;
-   istniejący, audytowany signer/key-management;
-   konfiguracja limitów i rezerwy SOL;
-   pozytywny test wszystkich walidatorów;
-   pozytywna reconciliation;
-   health-check Jupiter;
-   brak krytycznych błędów;
-   Paper testy i symulacje zakończone;
-   oddzielny testnet/devnet, jeśli architektura i dostępne usługi to
    wspierają, bez używania prawdziwych środków;
-   końcowa zgoda użytkownika przed pierwszym realnym swapem.

Nie twórz automatycznego mechanizmu, który odblokuje Live po spełnieniu
testów.

------------------------------------------------------------------------

## 10. Risk Engine i kill switch

Risk Engine musi zatwierdzić każdą kopię BUY i SELL zgodnie z
istniejącymi kontraktami. Nie twórz równoległego risk engine dla Copy
Trading.

Zweryfikuj i wykorzystaj istniejące limity, a brakujące zgłoś do
zatwierdzenia. Wymagane kategorie:

-   max order size;
-   max position size;
-   max exposure per token;
-   max exposure per source wallet;
-   max total copy exposure;
-   max open copy positions;
-   daily loss limit;
-   max drawdown;
-   min executable liquidity;
-   max price impact;
-   max slippage;
-   max quote age;
-   max source event age;
-   min SOL reserve;
-   max consecutive failures;
-   provider health;
-   wallet pause/blacklist;
-   token safety status.

Jeśli limit nie jest skonfigurowany, nie wymyślaj agresywnej wartości.
Zastosuj bezpieczny default (blokada nowych transakcji) albo wykorzystaj
już zatwierdzony limit centralnego Risk Engine.

Kill switch powinien mieć co najmniej:

-   globalny stop nowych Copy Trading entries;
-   stop per-wallet;
-   stop per-token;
-   stop Live execution;
-   stop całego modułu;
-   stan trwały po restarcie;
-   audyt: kto/kiedy/dlaczego aktywował i dezaktywował;
-   brak możliwości obejścia przez GUI/API lub ML.

------------------------------------------------------------------------

## 11. Persistence i migracje

Zidentyfikuj istniejący storage. Rozszerz go addytywnie. Nie twórz
drugiej bazy bez uzasadnienia.

Wymagane logiczne encje (mogą być tabelami lub istniejącymi
odpowiednikami):

-   tracked_wallets;
-   wallet_snapshots;
-   observed_chain_events;
-   normalized_swap_events;
-   copy_decisions;
-   copy_orders/intents;
-   copy_positions;
-   copy_fills;
-   quote_snapshots;
-   execution_attempts;
-   reconciliation_records;
-   copy_wallet_metrics;
-   module_state/checkpoints;
-   audit_events.

Każdy rekord musi mieć odpowiednie timestamps, status, provenance i
wersję schematu. Kwoty tokenów przechowuj jako integer raw units /
Decimal, nie float. PnL i ceny muszą mieć jawne decimals i walutę
bazową.

Migracje: - addytywne; - idempotentne; - bez kasowania danych; -
testowane na pustej bazie i kopii bazy ze starszym schematem; - z planem
rollback; - bez logowania danych wrażliwych.

------------------------------------------------------------------------

## 12. API / GUI

Najpierw zinwentaryzuj istniejące endpointy i UI. Rozszerz aktualny
panel, nie twórz równoległej aplikacji.

Minimalne funkcje:

### Overview

-   moduł status: ACTIVE / PAUSED / DEGRADED / EMERGENCY;
-   tryb: PAPER / LIVE_DISABLED / LIVE_ARMED;
-   status źródeł danych i Jupiter;
-   ostatni event i czas opóźnienia;
-   liczba obserwowanych walletów;
-   liczba pozycji Paper i Live osobno;
-   ekspozycja, PnL i drawdown osobno dla Paper/Live.

### Wallets

-   dodawanie/usuwanie/pausowanie publicznego adresu;
-   tag i sizing policy;
-   limity per-wallet;
-   statystyki, sample size i confidence;
-   ostatnia aktywność;
-   status danych i błędy.

### Activity

-   wykryte zdarzenia;
-   BUY/SELL/IGNORE i powód;
-   źródłowa signature;
-   token mint;
-   kwota źródłowa i proponowana kwota kopii;
-   quote Jupiter i jego wiek;
-   status Risk Engine;
-   status wykonania.

### Positions

-   token, wallet źródłowy;
-   wielkość, average entry;
-   executable exit quote;
-   unrealized/realized PnL;
-   koszty;
-   status pozycji;
-   ostatnia reconciliation;
-   rozdzielenie Paper i Live.

### Controls

-   pause/resume modułu;
-   pause wallet;
-   kill switch;
-   Live status i przyczyna blokady;
-   zmiana konfiguracji z walidacją backendową.

UI nigdy nie może samodzielnie ustawić statusu `LIVE_ENABLED=true`,
ominąć Risk Engine ani wywołać signer bez autoryzowanego backend flow.

Wartości nieznane/stale/degraded muszą być jawnie oznaczone. Nie pokazuj
fikcyjnego `0`, gdy dane są niedostępne.

------------------------------------------------------------------------

## 13. Observability i audyt

Każda decyzja i próba wykonania powinna dać się odtworzyć:

-   źródłowy wallet i signature;
-   znormalizowane balance deltas;
-   snapshot/slot i finality;
-   quote i route;
-   quote age;
-   sizing proposal;
-   Risk Engine decision i reason;
-   execution mode;
-   order id / requestId / signature (jeśli dotyczy);
-   actual fill i koszty;
-   reconciliation result;
-   wersja kodu/reguł;
-   correlation ID.

Logi: - strukturalne; - bez sekretów; - z rate-limitingiem powtarzanych
błędów; - bez ukrywania błędów krytycznych; - rozróżniające
`PAPER_SIMULATED` i `LIVE_CONFIRMED`.

Dodaj metryki: - source event lag; - quote latency; - quote stale
rate; - provider error/rate-limit rate; - duplicate events/orders
blocked; - decisions per reason; - execution success/failure; -
reconciliation mismatch; - Paper simulated net PnL; - Live realized net
PnL.

------------------------------------------------------------------------

## 14. Test plan --- obowiązkowy

Wszystkie testy jednostkowe i integracyjne mają być deterministyczne i
offline. Używaj mocków HTTP/providerów i testowej bazy. Nie wykonuj
realnych swapów.

### A. Wallet watcher / discovery

-   nowy wallet: baseline snapshot nie generuje BUY;
-   restart: brak powtórnego kopiowania starych eventów;
-   powtórzona signature: idempotent;
-   kilka swapów w jednej transakcji: odrębne eventy, jeśli źródło je
    rozróżnia;
-   failed transaction: brak kopiowania;
-   pending/unknown finality: brak kopiowania;
-   source gap: status degraded/unknown;
-   stary event: odrzucony;
-   transfer: nie jest BUY/SELL;
-   LP/staking/claim/bridge: nie jest BUY/SELL;
-   balance delta niezgodny z instrukcją: UNKNOWN.

### B. Normalizer

-   SOL → token BUY;
-   token → SOL SELL;
-   token A → token B jako sell A + buy B, jeśli dane to potwierdzają;
-   partial sell;
-   full close;
-   fee-only SOL delta nie jest swapem;
-   decimals/raw amount poprawne;
-   brak decimals/mint mismatch: fail-closed;
-   transakcja z wieloma tokenami: brak fałszywego uproszczenia.

### C. Jupiter

-   quote-only request nie przekazuje `taker`;
-   request amount w raw units;
-   quote dla dokładnego minta i ilości;
-   poprawny parsing route/out amount/fees;
-   brak route;
-   429;
-   5xx;
-   timeout;
-   invalid JSON/schema;
-   stale quote;
-   price impact ponad limit;
-   route zawiera nieoczekiwany mint;
-   cache nie zwraca quote dla innej ilości;
-   rate limiter respektuje keyless limit;
-   brak klucza nie powoduje awarii całego modułu, jeśli quote-only
    keyless działa;
-   endpoint wymagający klucza jest oznaczony jako unavailable, nie
    omijany.

### D. Copy decisions / sizing

-   wallet paused;
-   token safety rejected;
-   stale source event;
-   stale quote;
-   risk rejection;
-   source ratio sizing;
-   fixed sizing;
-   portfolio percent;
-   niewystarczające saldo;
-   rezerwa SOL;
-   max exposure;
-   max positions;
-   istniejąca pozycja w tokenie;
-   mała próba wallet score;
-   UNKNOWN event;
-   duplicate decision.

### E. Paper

-   BUY z aktualnym quote;
-   SELL z aktualnym quote;
-   PnL po kosztach;
-   quote unavailable: brak fill;
-   quote stale: brak fill;
-   opóźnienie i slippage modelowane jawnie;
-   Paper nie dotyka signer;
-   Paper nie zmienia live wallet balance;
-   Paper/Live ledgers są rozdzielone.

### F. Live (wyłącznie mock)

-   domyślnie zablokowany;
-   brak ręcznego unlock: brak order z taker;
-   risk rejection: brak order/sign;
-   nieprawidłowy quote: brak sign;
-   signer nie jest dostępny dla GUI/ML;
-   intent podpisywany tylko raz;
-   timeout: reconciliation przed retry;
-   duplicate intent: brak drugiej transakcji;
-   signature confirmed: ledger actual fill;
-   signature failed: brak fikcyjnego fill;
-   unknown status: nowe zlecenia wstrzymane;
-   kill switch blokuje nowe zlecenia;
-   restart po SUBMITTED nie powoduje ponownego wysłania.

### G. Persistence / GUI / regresja

-   migracja pustej bazy;
-   migracja istniejącej bazy;
-   idempotentna migracja;
-   restart i recovery;
-   API nie omija zabezpieczeń;
-   GUI odzwierciedla status backendu;
-   wszystkie istniejące testy regresji.

------------------------------------------------------------------------

## 15. Kolejność implementacji i bramki

### Etap 0 --- baseline audit

Audyt istniejącego kodu, diagram flow, baseline testów, raport. Bez
zmian runtime.

**Bramka:** zatwierdzony plan plików i ryzyk.

### Etap 1 --- event correctness i persistence

Napraw snapshot, checkpoint, deduplikację, finality, normalizację
BUY/SELL i recovery. Addytywne migracje.

**Bramka:** testy restartu/idempotencji/finality zielone; brak
fałszywych BUY/SELL.

### Etap 2 --- Jupiter quote adapter

Quote-only, parsing, rate limiting, cache, freshness, reason codes. Bez
signer i wykonania.

**Bramka:** testy Jupiter mock + potwierdzony aktualny kontrakt
oficjalnej dokumentacji. Żadne klucze ani płatne API nie są wymagane.

### Etap 3 --- Copy Decision + sizing + Risk Engine

Połącz eventy z quote, politykami sizingu i istniejącym Risk Engine. Nie
twórz alternatywnego risk managera.

**Bramka:** wszystkie decyzje audytowalne; brak ścieżki omijającej Risk
Engine.

### Etap 4 --- Paper execution + Position Manager

Realistyczne symulacje, koszty, pozycje, SELL, PnL i restart.

**Bramka:** Paper nie wykonuje transakcji; ledger jest spójny; PnL netto
i quote provenance są odtwarzalne.

### Etap 5 --- Live adapter (mock only)

Zbuduj kontrakty i pełny state machine Live: order, walidacja, signer
interface, execute, confirmation, reconciliation, idempotency. Używaj
wyłącznie mocków.

Jeśli nie istnieje zatwierdzony, bezpieczny mechanizm key management,
signer pozostaje interfejsem z `BLOCKED_PENDING_KEY_MANAGEMENT`.

**Bramka:** testy mock Live przechodzą; żaden test nie wysyła realnej
transakcji; `LIVE_ENABLED=false`.

### Etap 6 --- GUI/API i observability

Rozszerz istniejący panel i API o wallets, activity, positions, quote
status, PnL, controls i audyt.

**Bramka:** backend egzekwuje wszystkie uprawnienia; UI nie może
samodzielnie odblokować Live.

### Etap 7 --- pełna regresja i raport

Uruchom testy etapowe i całe dostępne test suite. Porównaj z baseline.
Sprawdź diff, migracje, logi i konfigurację.

**Bramka końcowa:** moduł może być oznaczony
`IMPLEMENTED — PAPER READY / LIVE CODE READY — LIVE DISABLED` tylko
wtedy, gdy wszystkie kryteria poniżej są spełnione. Jeśli część jest
zablokowana, raportuj `PARTIAL` lub `BLOCKED`, nie maskuj braków.

------------------------------------------------------------------------

## 16. Kryteria odbioru końcowego

### Copy Trading Core

-   [ ] Istniejący moduł został rozszerzony, nie zdublowany.
-   [ ] Snapshot nie generuje fałszywych zakupów.
-   [ ] Restart nie duplikuje eventów ani zleceń.
-   [ ] BUY/SELL wynika z wiarygodnych danych.
-   [ ] Finality i source gaps są obsłużone fail-closed.
-   [ ] Częściowe i pełne wyjścia działają poprawnie.

### Jupiter

-   [ ] Quote-only działa bez budowania i podpisywania transakcji.
-   [ ] Wycena jest powiązana z dokładną ilością i mintem.
-   [ ] Quote age, route, fees i price impact są rejestrowane.
-   [ ] Rate limits są respektowane.
-   [ ] Brak quote nie prowadzi do fikcyjnego fillu.
-   [ ] Nie dodano płatnego API ani nowego klucza bez zgody.

### Risk / Paper

-   [ ] Każda kopia przechodzi przez istniejący Risk Engine.
-   [ ] Sizing uwzględnia saldo, ekspozycję, płynność i koszty.
-   [ ] Paper wykorzystuje aktualne quote i jawny model symulacji.
-   [ ] Paper i Live są oddzielone w danych i statystykach.
-   [ ] PnL netto jest odtwarzalny.

### Live

-   [ ] Live adapter ma kompletny kontrakt i state machine.
-   [ ] Idempotency, confirmation i reconciliation są przetestowane.
-   [ ] Signer jest odizolowany.
-   [ ] Brak sekretów w `.env`, repo, logach i bazie.
-   [ ] Live jest domyślnie wyłączony.
-   [ ] Żaden prawdziwy swap nie został wykonany podczas implementacji.
-   [ ] Pierwszy realny swap wymaga osobnej, jawnej zgody użytkownika.

### Jakość

-   [ ] Migracje są addytywne i przetestowane.
-   [ ] Wszystkie nowe testy przechodzą.
-   [ ] Istniejące testy nie mają nowych regresji.
-   [ ] `git diff --check` i kompilacja zmienionych modułów przechodzą.
-   [ ] Dokumentacja i GUI opisują rzeczywisty stan, bez fikcyjnych
    danych.

------------------------------------------------------------------------

## 17. Raporty wymagane od OpenCode

Utwórz:

1.  `docs/reports/COPY_TRADING_BASELINE_AUDIT.md`
2.  `docs/reports/COPY_TRADING_IMPLEMENTATION_REPORT.md`
3.  `docs/reports/COPY_TRADING_TEST_MATRIX.md`
4.  `docs/reports/COPY_TRADING_LIVE_READINESS.md`

Raport końcowy musi zawierać:

-   HEAD przed i po;
-   status repo przed i po;
-   listę zmienionych plików;
-   diagram rzeczywistej architektury po zmianach;
-   opis migracji;
-   pełne komendy i wyniki testów;
-   baseline vs final;
-   przykładowe zdarzenia wejściowe i decyzje;
-   przykładowy quote i symulowany fill z wyraźnym oznaczeniem danych
    testowych;
-   potwierdzenie, że nie wykonano prawdziwych transakcji;
-   status Live: READY / BLOCKED / PARTIAL z konkretnymi powodami;
-   pozostałe ograniczenia źródeł publicznych i rate limits;
-   instrukcję uruchomienia Paper;
-   instrukcję bezpiecznego, ręcznego odblokowania Live na przyszłość
    --- bez odblokowywania go teraz.

Nie commituj automatycznie, jeśli repozytorium ma niezacommitowane
zmiany użytkownika lub workflow nie jest jasny. Jeśli commity są
standardem projektu, twórz małe, osobne commity etapowe po zielonej
bramce.

------------------------------------------------------------------------

## 18. Zakończenie zadania

Po ukończeniu etapów zatrzymaj się. Nie uruchamiaj Live i nie wykonuj
realnego swapu. Nie rozpoczynaj kolejnych, niepowiązanych etapów
roadmapu.

W odpowiedzi dla użytkownika podaj:

1.  co zostało faktycznie zaimplementowane;
2.  co potwierdzają testy;
3.  co pozostało zablokowane;
4.  czy Paper jest gotowy;
5.  czy Live jest kodowo gotowy, czy nadal wymaga key management /
    innych warunków;
6.  dokładne komendy uruchomienia i weryfikacji;
7.  commit hash, jeśli utworzono commit.

**Docelowy stan po tym zadaniu: kompletny moduł Copy Trading z jednym
wspólnym Core, realistycznym Paper, przygotowanym Live adapterem i Live
domyślnie wyłączonym.**
