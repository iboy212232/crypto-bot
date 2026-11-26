# Cleanup i poprawki — 2026-11-26

## Co zmieniono
- Naprawiono alokator portfelowy: końcowe wagi respektują twarde limity min/max; niewykorzystany budżet pozostaje w gotówce.
- Brak wiarygodnych metryk lub nie-dodatni wynik skorygowany o niepewność kończy się `WAIT`, zamiast równomiernego rozdzielenia kapitału.
- Walidacja wejść alokatora odrzuca niepoprawne limity, ekspozycję i korelację.
- Bramki promocji modeli działają fail-closed: brak wymaganych metryk, brak stabilności albo brak driftu przy skonfigurowanym limicie blokuje promocję.
- Historyczne plany i raporty przeniesiono do `docs/archive/historical/`; nie usunięto ich.
- Usunięto z paczki lokalne sekrety (`.env` i kopie), `.git`, cache Pythona oraz lokalny stan runtime. `.env.example` pozostaje.

## Ważne przy pierwszym uruchomieniu
1. Skopiuj `.env.example` do `.env` i uzupełnij własne ustawienia.
2. Lokalne pliki stanu i pamięci zostaną odtworzone przez aplikację; ta paczka nie zawiera poprzedniego stanu runtime.
3. Pozostaw `LIVE_MODE=off` podczas weryfikacji.

## Weryfikacja
- `python -m pytest -q ml/tests` — 326 passed.
- `python -m pytest -q tests/test_bot_logic.py tests/test_entry_slippage.py tests/test_stage7_integration.py tests/test_token_safety.py tests/test_x_verify.py` — 57 passed (3 subtests).
- Pełna kolekcja `tests/` nie mogła zostać uruchomiona: środowisko audytu nie ma pakietu `solders`, wymaganego przez `jupiter_exec.py` w dwóch modułach testowych.

## Bezpieczny zakres
Nie zmieniano logiki składania prawdziwych swapów ani nie włączano LIVE. Zmiany dotyczą wyłącznie alokacji, bramek promocji modeli i porządkowania paczki.
