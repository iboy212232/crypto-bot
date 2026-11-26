# Copy Trading — Stage 2: Jupiter Quote-Only Adapter

**Data:** 2026-11-26
**HEAD:** `a25d64da98d782cee9c1708c9cbd130ffe0212ca` (bez zmian)
**Tryb:** PAPER/quote-only. Nie wykonano żadnego swapu, podpisu ani transferu. LIVE pozostaje wyłączony i nietknięty.

## 1. Zakres

Dodano osobny adapter wycen `ml/ml_base/jupiter_quote.py`, niezmieniający istniejącego `jupiter_exec.swap()`. Adapter:

- wywołuje wyłącznie `GET https://api.jup.ag/swap/v2/order` bez parametru `taker` (tryb `QUOTE_ONLY`);
- nie importuje Keypair/VersionedTransaction/signera, nie wywołuje `/execute`, nie czyta klucza API;
- wysyła `inputMint`, `outputMint`, `amount` w raw units oraz opcjonalnie `slippageBps`;
- odrzuca odpowiedzi bez route / z uszkodzonym amount / z niezgodnymi mintami / z nieoczekiwanym mintem w trasie;
- parsuje `priceImpact` jako punkty procentowe; przestarzałe `priceImpactPct` jest tylko odnotowywane w reason codes, nigdy nie używane do decyzji;
- rejestruje `route`, `requestId`, `feeBps`, `platformFee`, `signatureFeeLamports`, `prioritizationFeeLamports`, `rentFeeLamports`, `quote_age_ms`, `response_ms`, `provider` i surową, zredagowaną odpowiedź;
- stosuje keyless limit 0.5 RPS / 30 requestów w 60-sekundowym oknie sliding, request coalescing i `BoundedSemaphore`;
- rozróżnia `NO_ROUTE`, `RATE_LIMITED` ( lokalny i 429 z `x-ratelimit-reset`), `PROVIDER_ERROR` (401/403/5xx/błąd providera), `TIMEOUT`, `INVALID_RESPONSE`, `INVALID_REQUEST`, `STALE`, `PRICE_IMPACT_TOO_HIGH`, `ROUTE_MINT_MISMATCH`;
- oznacza `acceptable=False` dla każdego stanu błędu lub nieświeżego quote; quote jest estymacją, nigdy wypełnieniem;
- zapisuje idempotentne snapshoty do nowej, addytywnej tabeli `copy_quote_snapshots` w tej samej bazie co pozostałe zdarzenia copy;
- udostępnia `exit_quote()` z osobnym, dłuższym limitem wieku (20 s vs 10 s dla wejścia) i `health()` do GUI.

## 2. Weryfikacja kontraktu Jupiter (2026-11-26)

Oficjalna dokumentacja (`https://developers.jup.ag/docs/api-reference/swap/order`, `https://developers.jup.ag/docs/portal/rate-limits`) potwierdziła:

- `GET /swap/v2/order` bez `taker` zwraca `transaction: null` — quote-only;
- `priceImpact` to punkty procentowe; `priceImpactPct` jest przestarzałe;
- V2 nie ma top-level `fees`; opłaty są w polach `feeBps`, `platformFee`, `signatureFeeLamports` itd.;
- keyless: 0.5 RPS / 30 requestów na 60 s sliding window, limit wg organizacji; `/execute` ma osobny keyless bucket 20 RPS;
- 429 zawiera `x-ratelimit-reset` z bezwzględnym timestampem Unix.

Nie dodano klucza API, płatnego planu ani obejścia limitów.

## 3. Testy

Nowy plik: `ml/tests/test_copy_stage2.py` — 16 deterministycznych, offline testów z mockiem HTTP i wstrzykiwanym zegarem:

- brak `taker`/klucza, raw amount, poprawny parsing trasy/opłat/impactu;
- `priceImpactPct` nie jest używany jako wartość procentowa;
- limit impactu, brak route, route endpoint mismatch, nieoczekiwany mint;
- 429 / 503 / timeout / niepoprawny JSON — fail-closed;
- cache wyłącznie dla dokładnej pary i ilości;
- stary quote odrzucany; limiter 0.5 RPS; coalescing;
- invalid request nie wywołuje HTTP;
- osobny limit wieku dla exit quote;
- brak signera i ścieżki `/execute`;
- idempotentny zapis snapshotu w tymczasowej bazie.

Wyniki:

```
PYTHONPATH=. python3 -m unittest ml.tests.test_copy_stage2 -v
Ran 16 tests in 2.047s — OK
```

Regresja (bez zmian względem baseline poza dodanymi testami):

```
PYTHONPATH=. python3 -m unittest discover -s tests
Ran 62 tests — failures=3 (wszystkie pre-existing w tests/test_entry_slippage.py)

PYTHONPATH=. python3 -m unittest discover -s ml/tests
Ran 550 tests — errors=1 (pre-existing test_bot_capture KeyError 'pool|momentum_fast'), skipped=6
```

Poprawki w trakcie testów: usunięto niezdefiniowaną zmienną `quote_age_ms` w `_parse_order` (`quote_age_ms=0`, wiek liczony w `_storable`); test braku signera oparto na kontrakcie adaptera zamiast na tekście dokumentacji modułu.

`python3 -m py_compile` dla wszystkich zmienionych plików: OK. `git diff --check`: czysty.

## 4. Bramka etapu

**PASSED.** Adapter quote-only jest gotowy do użycia przez Stage 3/4. Nie podpisano ani nie wysłano żadnej transakcji. `jupiter_exec.py` i ścieżka Live pozostały nietknięte.

## 5. Pozostałe ograniczenia

- Keyless 0.5 RPS wymaga rzadkiego odpytywania; w Stage 3/4 koordynacja z istniejącym Jupiter wrapperem powinna współdzielić ten adapter zamiast dodawać nowe żądania.
- Dane Price V3 pozostają poza zakresem; nie dodano klucza do żadnego endpointu.
- Brak quote nadal oznacza brak fillu / `WAIT` — nie jest to jeszcze podłączone do decyzji copy (Stage 3).
