# Jak działa bot

[← wiki](README.md)

```text
nowe pule → tanie filtry → bezpieczeństwo tokena → 4 strategie → pozycja → wyjście → raport i pamięć
```

Bot **nie jest snajperem**: nowe pule widzi co `SCAN_SEC` (150 s), więc część ruchu już się odbyła.

## 1. Skan

Pule z GeckoTerminal i DexScreener, bez duplikatów. Obserwowanych jest najwyżej `MAX_WATCH` (100),
a pierwszeństwo mają pule z otwartą pozycją i największą płynnością.

## 2. Tanie filtry

- płynność ≥ `MIN_LIQ`,
- wiek między `MIN_AGE_MIN` a `MAX_AGE_H`,
- co najmniej 3 sprzedaże w 5 minut (brak sprzedaży to typowy honeypot),
- co najmniej 5 kupujących w 5 minut, jeśli źródło podaje tę liczbę,
- cena większa od zera.

## 3. Bezpieczeństwo tokena

1. Dane mintu z RPC: odrzucenie przy aktywnym mint albo freeze authority oraz przy rozszerzeniach
   Token-2022 (transfer fee, permanent delegate, transfer hook, non-transferable, default state).
2. RugCheck: odrzucenie przy ryzyku na poziomie `danger`. Brak odpowiedzi też blokuje wejście
   (`REQUIRE_RUGCHECK=true`), a bot spróbuje ponownie.
3. Opcjonalnie X/Twitter (`X_VERIFY_REQUIRED`): wiek konta, obserwujący, posty.
4. Przy wejściu: wycena Jupitera i test „kup i od razu sprzedaj” (`ROUNDTRIP_MIN`).

Żaden filtr nie gwarantuje bezpieczeństwa. Token może przejść wszystko i spaść o 100%.

## 4. Strategie (ramiona)

| Ramię | Wejście | Target | Trailing | Stop |
|---|---|---|---|---|
| `momentum_fast` | 5 min ≥ +5%, 1 h ≥ +10%, więcej kupna niż sprzedaży | +10% | 5% | -10% |
| `momentum_slow` | 5 min ≥ +3%, 1 h ≥ +25%, więcej kupna niż sprzedaży | +12% | 6% | -12% |
| `dip_after_pump` | 1 h ≥ +30%, 5 min od -20% do -8%, kupno ≥ 0,7 sprzedaży | +8% | 4% | -10% |
| `buy_flow` | ≥ 25 kupujących, kupno/sprzedaż ≥ 1,8, 5 min na plusie | +10% | 5% | -10% |

Każda pozycja żyje najwyżej 15 minut. Jedna pula dostaje jedną turę wejść (może wejść kilka
pasujących ramion naraz). Najwyżej `MAX_OPEN_PER_ARM` (10) pozycji na ramię. Definicje: `ARMS`
i `entry_signal` w `dex_bot.py`.

## 5. Rozmiar pozycji (papier)

`TRADE_USD × mnożnik ryzyka × alokacja`, potem kolejno:

1. limit `MAX_POSITION_USD` (gdy 0: `TRADE_USD × MAX_RISK_MULT`),
2. nie więcej niż wolne środki portfela demo,
3. zmniejszenie tak, by modelowany poślizg nie przekroczył `MAX_ENTRY_SLIPPAGE_PCT`,
4. poniżej 1 USD pozycja nie powstaje.

Mnożnik ryzyka zaczyna od 1,0 i rośnie za dużą płynność, mocny sygnał, przewagę kupujących,
dobrą historię w pamięci i (tylko `AI_MODE=veto`) pewność modelu. Górą jest `MAX_RISK_MULT`.

## 6. Wyjścia (papier)

Sprawdzane w tej kolejności:

1. **liq-collapse** — płynność spadła poniżej połowy tej z wejścia,
2. **stop**,
3. **trailing** — cena doszła do targetu i cofnęła się od szczytu,
4. **target**,
5. **czas** — 15 minut.

Ceny otwartych pozycji odświeżane są co `POSITION_TICK_SEC` (2 s).

Model kosztów: poślizg `1% + 2 × pozycja / płynność`, opłata 0,5% na stronę, przy liq-collapse
dodatkowa kara 50%. Cena ponad 50× wejścia jest traktowana jako błędny odczyt i pomijana.
Linia `[GAP]` w logu pokazuje, o ile faktyczne wyjście było gorsze od stopa.

## 7. Raport i champion

Co `REPORT_SEC` (10 min):

```text
RAPORT | obserwowane: 20 | otwarte: 3 | champion: momentum_fast
  momentum_fast   n=31 win=55% śr=+4.2% med=+1.8% najgorsza=-10%
```

Liczone z ostatnich 60 transakcji ramienia. **Champion** wymaga co najmniej 30 transakcji,
dodatniej średniej i mediany powyżej -5%. Tylko champion (albo `LIVE_ARM`) może handlować w LIVE.

## 8. Pamięć

Bot zapisuje warunki wejścia (ramię, płynność, wiek, momentum) i wynik.

- seria strat w podobnych warunkach daje `WARN` i blokadę (`PAMIĘĆ blokuje`),
- po stracie podobne wejścia czekają 30 minut,
- strata ≤ `MEMORY_SHOCK_PCT` (-50%) blokuje od razu,
- seria zysków daje `PATTERN`, który powiększa pozycję.

## 9. Tryb adaptacyjny (tylko papier)

Przy `PAPER_ADAPTIVE_MODE=true` (domyślnie) profil z `ml/ml_base/adaptive_strategy.py` wybiera
aktywne ramiona i dzieli między nie kapitał. Może też wstrzymać wszystkie wejścia (`WAIT`).
Z `false` grają wszystkie cztery, co jest potrzebne, jeśli chcesz je porównywać.

## 10. Wątki w tle

| Co | Jak często |
|---|---|
| tick (dane, wejścia, wyjścia) | `TICK_SEC` 30 s |
| pozycje LIVE | `LIVE_TICK_SEC` 5 s |
| copy trading | `COPY_TICK_SEC` 60 s, osobny wątek |
| obserwator odrzuconych tokenów | `OBSERVER_TICK_SEC` 60 s, osobny wątek |
| retencja | raz na dobę |

## 11. Copy trading i ML

**Copy trading** śledzi portfele KOL / smart money i zapisuje papierowe pozycje. Auto-copy włącza
`COPY_AUTO_COPY=YES`; prawdziwe kopiowanie jest zablokowane.

**ML** zbiera cechy i wyniki, trenuje modele-kandydatów i je ocenia. Nie decyduje o transakcjach.
Komunikat o nieudanym treningu kandydata zwykle oznacza, że model nie przeszedł progu jakości.
Szczegóły: [pakiet ML](../../ml/README.md), [analityka](../ANALYTICS.md).
