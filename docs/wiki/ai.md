# Doradca AI

[← wiki](README.md)

Opcjonalny. Działa z każdym endpointem zgodnym z OpenAI `/chat/completions`. Nie dotyka portfela.

| `AI_MODE` | Działanie |
|---|---|
| `off` | domyślnie |
| `shadow` | pyta model, gdy ramię chce wejść, i tylko zapisuje werdykt |
| `veto` | model może zablokować wejście LIVE i powiększyć pozycję przy pewnym „allow” |
| `helper` | tylko odpowiada na pytania w panelu |

Ustawienia: `AI_ADVISOR_URL`, `AI_ADVISOR_KEY`, `AI_ADVISOR_MODEL`, `AI_TIMEOUT` (20 s),
`AI_FAIL_MODE` (`open` = brak werdyktu wpuszcza, `closed` = blokuje),
`AI_MAX_INPUT_CHARS` (6000).

Model dostaje tylko metryki rynku i nazwę tokena (oczyszczoną ze znaków sterujących, do 40
znaków), oznaczone jako niezaufane dane.

## Test shadow

Pytanie: czy wejścia, które model chciał odrzucić, wypadają gorzej od reszty?

1. Ustaw `AI_MODE=shadow` i dane endpointu.
2. Werdykty trafiają do `ai_verdicts.jsonl`.
3. Raport (potrzebuje co najmniej 30 transakcji w każdej grupie):
   `docker compose exec webui python tools/ai_shadow_report.py`

`ai_asks.jsonl` liczy, ile zapytań bot by wysłał, także przy `AI_MODE=off`. Warto to sprawdzić
przed wyborem dostawcy, bo darmowe plany mają niskie limity dzienne.
