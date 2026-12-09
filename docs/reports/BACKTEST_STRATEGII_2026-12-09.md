# Backtest korekt strategii paper (2026-12-09)

Dane: `server_export` z 2026-12-07 12:30 (1442 transakcji, 723 pule). **Eksport poprzedza commit 6d535a3 (tick pozycji co 2 s, 13:06)**, więc wszystkie stopy w nim to stare, spóźnione stopy (śr. -31%).
Skrypty: `tools/strategy_data.py`, `tools/strategy_backtest.py`, `tools/strategy_extra.py` (`python tools/strategy_backtest.py <server_export>`).
Metoda: CI 95% z bootstrapu po pulach (ramiona jednej puli nie są niezależne), podział czasowy train 60% / test 40%. Płynność z kubełków `dex_memory` (<10k, 10-30k, 30-100k, 100k+).

## Wyniki (E = średni wynik na transakcję, $)
| kandydat | N (pule) | E [CI] | PF | train → test E |
|---|---|---|---|---|
| bez filtra | 1442 (723) | -2,23 [-3,00; -1,50] | 0,53 | -2,56 → -1,73 |
| liq ≥ 10k | 703 (329) | -1,20 [-2,14; -0,38] | 0,66 | -1,10 → -1,43 |
| liq ≥ 30k | 114 (50) | +0,05 [-2,14; +2,65] | 1,02 | +0,32 → -0,81 |
| mint z końcówką pump | 861 (415) | -0,98 [-1,80; -0,18] | 0,72 | -0,76 → -1,27 |
| mint bez pump | 581 (308) | -4,08 [-5,28; -2,80] | 0,36 | -4,96 → -2,53 |
| liq ≥ 10k i pump | 528 | — | — | -0,53 → -1,26 |
| bez buy_flow / tylko dip_after_pump | 1265 / 180 | -2,25 / -0,60 | 0,53 / 0,83 | bez poprawy |

- **Żaden filtr nie daje udowodnionego plusa.** Wszystkie CI dla E poza pewnym wyjątkiem obejmują zero lub leżą pod nim; test 40% pokazuje E ujemne dla każdego wariantu.
- **liq-collapse zależy od płynności:** <10k 11,6%, 10-30k 6,8%, ≥30k 0% (0 z 114; przy stawce 8% szansa na to ≈ 7e-5). To jedyny mocny, istotny wynik. Ale przewaga ≥30k to tylko 8% transakcji (~15/dobę), a E nadal nie jest różne od zera.
- **pump vs nie-pump:** różnica E +3,1 $ (CI +1,6..+4,6), znak stabilny w train (+4,2) i test (+1,26 [-0,57; +3,11]); efekt trzyma się w każdym kubełku płynności. Mechanizm jest wiarygodny (świeże tokeny pump.fun mają inny profil), ale test nie jest już istotny.
- **Rozmiar:** średni pnl% nie zależy od rozmiaru (-10,6 / -9,0 / -9,3%), więc zmniejszanie pozycji skaluje stratę, nie poprawia przewagi.
- **Wyjścia:** nie mogę ich uczciwie testować na tych danych (ślady kończą się na realnym wyjściu, mediana 2 ticki, stopy z lagiem 66 s). Górna granica, gdyby stop trafiał w SL+3 pp (zakładając brak gapów): E -0,77 (PF 0,76), z liq ≥ 10k E -0,13 [-0,98; +0,61], z liq ≥ 30k +1,15 [-0,56; +3,45]. To scenariusz, nie wynik.
- Wniosek ogólny: strata jest głównie w ogonach (stopy z poślizgiem czasowym i liq-collapse), nie w trafności wejść (win 46%).

## Co zmieniono
- `PAPER_NONPUMP_SIZE_MULT` (domyślnie 1 = bez zmian; 0 = nie wchodź w mint bez końcówki `pump`; 0,5 = połowa rozmiaru). Tylko pozycje paper. Testy: `tests/test_nonpump_size.py`.
- Bez zmian w kodzie, ale poparte danymi, wystarczy env: `PAPER_MIN_LIQUIDITY_USD=10000` (istnieje, działa przy LIVE_MODE=quote), `PAPER_ADAPTIVE_MODE=false`.
- Nie zmieniałem wyjść, rozmiaru bazowego ani logiki stopów: brak danych po 6d535a3.

## Do zatwierdzenia / następny krok
1. Świeży eksport paper po wdrożeniu ticka 2 s (trades, `dex_memory.jsonl`, `ai_asks.jsonl`, trails). Dopiero on pozwoli ocenić stopy i parametry wyjść.
2. Do testu A/B na paper: `PAPER_MIN_LIQUIDITY_USD=10000` (zmniejsza liq-collapse o ~połowę, traci połowę transakcji), potem `PAPER_NONPUMP_SIZE_MULT=0,5`.
3. `PAPER_ADAPTIVE_MODE=false` nie da się ocenić z eksportu (brak historii profilu); sensowne tylko jako uproszczenie eksperymentu.

## Aktualizacja: dane po ticku 2 s (pobrane z serwera 9.12 ok. 13:35, tylko odczyt)
Nowy eksport: `server_export/20261209/` (trades.sqlite3, dex_memory, ai_asks, dex_trails, dex_shadow, bot.log z crona `botlog_collect`, env bez sekretów). Środowisko po 7.12: `MIN_LIQ=30000`, `PAPER_ADAPTIVE_MODE=false`, tick pozycji 2 s.
- Transakcje po 6d535a3: **32 (14 pul, 23 z końcówką pump), suma +19,9 $, win 75%, PF 2,06, E na pulę +0,26 $** (zakres średnich po pulach -5,8..+4,3). Po 9.12 11:12 nie było już wyjść; ok. 14 transakcji na dobę.
- Stopy po ticku 2 s: -14,4 / -15,6 / -13,1 / -15,7% (momentum, SL 10-12%) i jeden -29% (dip, SL 10%), czyli koniec średnich -31%. Zero liq-collapse.
- N=14 pul: CI średniej obejmuje zero (szacunkowo ±1,2 $). To zgodne ze scenariuszem górnej granicy (liq≥30k po ścięciu stopów: +1,15 $), ale nie jest dowodem.
- Zebranie 300 transakcji przy 14/dobę zajmie ok. 3 tygodni; na progu 10k byłoby kilka razy szybciej.

## Aktualizacja 2: większa próba z ml_events.sqlite3 (decisions, 20.11-9.12)
Cron na serwerze robi tylko `botlog_collect.py` (co 3 min, bot.log od 4.12 13:09, 4,4 MB). Właściwa historia leży w `ml_events.sqlite3` (2,6 GB, kontener): `decisions` 3625 (2055 z wynikiem, z cechami: płynność, wiek, m5/h1, buy/sell, holderzy), `rejections` 155 tys. i `observation_schedules` (ceny odrzuconych po 5/15/30/60 min, 20 436 zaobserwowanych). Eksport: `server_export/20261209/ml_decisions.jsonl`, `ml_observations.jsonl`. Skrypt: `tools/strategy_decisions.py`. Wynik % bez rozmiaru, CI po mintach, głównie sprzed ticka 2 s.
- pump vs nie-pump: -9,2% vs -19,2% (N 1268/787); na TEST 40%: -5,4% [-10,6; -0,1] vs -17,0% [-23,7; -10,7]. Efekt przetrwał większą próbę.
- Płynność: <10k -17,9%, 10-20k -10,1%, 20-30k -17,4%, ≥30k ok. -1,5% (N=265, CI obejmuje 0); liq-collapse 13% → 8% → 2,7% → 1,2%.
- ≥30k i pump: +1,3% [-10,0; +12,6]; ≥30k nie-pump -7,9% [-12,3; -0,8].
- Brak liczby holderów w cechach: -17,6% (N=383) vs -3..-5% przy znanej liczbie; to cecha danych, nie przyczyna.
