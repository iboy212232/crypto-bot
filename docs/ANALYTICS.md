# Analityka ML i on-chain (Stages 9–14)

Ten dokument opisuje **opcjonalną** warstwę analityczną w `ml/ml_base/`.
Jest przeznaczony dla osób, które chcą czytać dane, eksperymentować z ML
albo rozwijać projekt. **Nie musisz tego znać, żeby uruchomić bota w trybie
papierowym.**

## Najważniejsza zasada

Moduły analityczne są odseparowane od ścieżki handlowej:

- nie podpisują i nie wysyłają transakcji,
- nie zmieniają limitów ryzyka,
- nie włączają trybu LIVE,
- błąd dostawcy danych kończy się brakiem/nieznaną informacją, a nie
  pozornie bezpieczną wartością.

Innymi słowy: analityka **obserwuje i opisuje**, ale nie autoryzuje transakcji.

## Stage 9 — On-chain intelligence (`ml/ml_base/onchain.py`)

- Ujednolica dane o tokenach i pulach z adapterów GeckoTerminal, GMGN i RPC:
  market cap, FDV, holderzy, koncentracja, aktywność KOL/smart money,
  bundle/rug, płynność, wolumen i opłaty.
- Adaptery są testowalne offline; wspólny klient zapewnia timeout, retry,
  cache, rate limiting i circuit breaker.
- `OnchainIntel` normalizuje odpowiedzi dostawców; brakujące dane pozostają
  `None`, a wynik ma poziom confidence i listę źródeł.
- Snapshoty są dopisywane do tabeli `onchain_snapshots` w SQLite; dostępne są
  odczyt pojedynczego snapshotu i podsumowanie.
- Brak danych o opłacie nie jest traktowany jako opłata 0 bps. Zero oznacza
  wyłącznie wartość jawnie zwróconą przez dostawcę.

## Stage 10 — Wallet tracking (`ml/ml_base/wallet.py`)

- Adaptery GMGN i Solana RPC pobierają publiczne dane portfela: saldo,
  holdings, PnL, transakcje i etykiety, o ile dostawca je udostępnia.
- Warstwa ma timeout, retry, cache, rate limiting i circuit breaker; nie
  wymaga klucza prywatnego do odczytu publicznego adresu.
- Snapshoty trafiają addytywnie do tabeli `wallet_snapshots`. Nieznane pola
  pozostają nieznane; błędy źródeł nie są interpretowane jako zerowe saldo.
- Import adresu do watchlisty nie uruchamia sam z siebie pobierania danych.
  Pobieranie wymaga osobnego wywołania adaptera/trackera.

## Stage 11 — Copy-trading signals (`ml/ml_base/copy_trading.py`)

- `CopyWatchlist` przechowuje publiczne adresy, etykiety (KOL, smart money,
  whale), status i notatki w tabeli `copy_watchlist`.
- `detect_copy_signals(current, previous)` porównuje snapshoty i może wykryć
  nowe holdingi (buy), znikające holdingi (sell) lub wzrost liczby transakcji
  (activity/transfer).
- Sygnały są obserwacyjne i mogą być przechowywane w tabeli `copy_signals`;
  `CopyTrader` pozostaje wyłączony domyślnie (`DEFAULT_COPY_ENABLED = False`).
- Nie ma tu automatycznego kopiowania transakcji, podpisywania ani wysyłania
  zleceń. Dane sygnału nie stanowią zgody na handel.

**Operacyjne uruchomienie (Stage 11 — advisory/paper):**

- Bot automatycznie sprawdza obserwowane portfele co `COPY_TICK_SEC` sekund
  (domyślnie 60 s).
- Dla każdego adresu z `copy_watchlist` (`enabled_only`) pobiera aktualny
  snapshot z łańcucha, porównuje z poprzednim i zapisuje sygnały do tabeli
  `copy_signals`.
- `COPY_CONFIDENCE_MIN` (low/medium/high) określa próg dokładności dla
  auto-copy.
- `COPY_AUTO_COPY=YES` uruchamia papierowe auto-kopiowanie (zapis `copied=1`);
  domyślnie wyłączony.
- Konfiguracja: `COPY_TICK_SEC`, `COPY_CONFIDENCE_MIN`, `COPY_AUTO_COPY`
  w `.env`.
- Panel WWW pokazuje podsumowanie sygnałów pod `/api/state` →
  `copy_trading`.

## Stage 12 — KOL Tracking (`ml/ml_base/kol.py`)

- `detect_kol_signals(current, previous, watchlist)` wykorzystuje porównanie
  snapshotów Stage 11 i zachowuje sygnały z portfeli oznaczonych jako KOL lub
  smart money.
- `kol_consensus(signals)` agreguje sygnały na mint, liczy unikalne portfele
  kupujące/sprzedające, liczbę i wartość sygnałów, kierunek netto, poziom
  konsensusu oraz strength 0–1. Transfery nie wpływają na kierunek.
- Domyślne okno konsensusu wynosi 1 godzinę; poziomy medium/high wymagają
  odpowiednio co najmniej 2/3 różnych portfeli.
- `KOLTracker` udostępnia watch/unwatch, sprawdzenie snapshotu, konsensus,
  top tokens i podsumowanie. Sygnały są dopisywane do `kol_signals`.
- Wynik jest wyłącznie advisory: `can_place_trade` zawsze jest `False`.

## Stage 13 — Fee Analysis (`ml/ml_base/fees.py`)

- `analyze_fees()` wylicza szacowany koszt round-trip w bps: opłata buy +
  sell + dwie opłaty transferowe (jeśli znane) + szacowany slippage.
  Udostępnia też koszt procentowy, confidence i flagi ostrzegawcze.
- Poziomy kosztu: low, medium, high, extreme lub unknown. Brak wszystkich
  danych o opłatach pozostawia koszt jako `None` i ryzyko `unknown`; nie
  zakłada zera.
- `is_fee_acceptable()` jest wyłącznie pomocniczym/advisory gate. Nieznany
  koszt jest nieakceptowalny (fail-closed); funkcja nie autoryzuje transakcji.
- Analizy można zapisywać addytywnie w tabeli `fee_analyses`;
  `FeeAnalyzer` udostępnia fetch, odczyt i podsumowanie.

## Stage 14 — Token risk i market-cap depth (`ml/ml_base/token_risk.py`)

- `analyze_token_risk()` oblicza przejrzysty score 0–100 i flagi ryzyka na
  podstawie FDV względem market cap, płynności, relacji market cap/liquidity,
  koncentracji i liczby holderów, bundle rate, rug ratio oraz wolumenu.
- Wynik zawiera wartości źródłowe, wyliczone wskaźniki, dostępność danych,
  confidence, score, poziom low/medium/high/extreme/unknown i wyjaśniające
  flagi.
- Brak pomiarów daje `risk=unknown`, `risk_score=None`; ujemne i niepoprawne
  pomiary nie mogą zostać przedstawione jako bezpieczne wartości.
- `is_risk_acceptable()` odrzuca wynik nieznany. Jest wyłącznie advisory i nie
  zmienia limitów bota ani nie zatwierdza zleceń.
- Analizy można zapisywać addytywnie w tabeli `token_risk_scores`;
  `TokenRiskAnalyzer` udostępnia fetch, odczyt i podsumowanie.

## Pozostałe moduły analityczne

| Moduł | Co robi |
|---|---|
| `ml_base/autopsy.py` | analiza po fakcie: dlaczego wejście wyglądało dobrze/źle |
| `ml_base/features.py` | zamiana danych puli na cechy liczbowe |
| `ml_base/market_regime.py` | klasyfikacja reżimu rynku (bull/bear/sideways itd.) |
| `ml_base/rejection_observer.py` | pasywna obserwacja odrzuconych tokenów po 5/15/30/60 min |
| `ml_base/shadow.py` | zapis predykcji „na boku”, bez wpływu na handel |
| `ml_base/store.py` | SQLite: decyzje, audyty, odrzucenia, wyniki |
| `ml_base/train.py` | chronologiczny trening modeli (offline) |
| `ml_base/evaluation.py` | metryki, kalibracja, drift |
| `ml_base/adaptive_strategy.py` | ranking ramion dla trybu PAPER |
| `ml_base/strategy_performance.py` | wyniki strategii w podziale na reżim rynku |

## Jak uruchomić testy ML

```bash
pip install -r ml/requirements-ml.txt
PYTHONPATH=. python -m unittest discover -s ml/tests
```

Na Windows PowerShell:

```powershell
$env:PYTHONPATH="."
python -m unittest discover -s ml/tests
```

Dwa testy mogą zostać pominięte/errorować, jeśli nie masz zainstalowanego
`scikit-learn` — to zależność opcjonalna.

## Gdzie szukać szczegółów

- `ml/README.md` — instrukcja pakietu ML,
- `ml/INTEGRATION_NOTES.md` — notatki integracyjne,
- `docs/reports/` — raporty z etapów 1–3 i audytu,
- `PROJECT_MAP.md` — mapa całego projektu.
