# AI advisor

[← wiki](README.md)

Optional. Works with any endpoint compatible with OpenAI `/chat/completions`. It never touches the wallet.

| `AI_MODE` | Behaviour |
|---|---|
| `off` | default |
| `shadow` | asks the model when an arm wants to enter, and only records the verdict |
| `veto` | the model can block a LIVE entry and enlarge a position on a confident "allow" |
| `helper` | only answers questions in the dashboard |

Settings: `AI_ADVISOR_URL`, `AI_ADVISOR_KEY`, `AI_ADVISOR_MODEL`, `AI_TIMEOUT` (20 s),
`AI_FAIL_MODE` (`open` = a missing verdict lets the entry through, `closed` = blocks it),
`AI_MAX_INPUT_CHARS` (6000).

The model gets only market metrics and the token name (stripped of control characters, up to 40
characters), marked as untrusted data.

## The shadow test

Question: do entries the model wanted to reject perform worse than the rest?

1. Set `AI_MODE=shadow` and the endpoint details.
2. Verdicts go to `ai_verdicts.jsonl`.
3. The report (needs at least 30 trades in each group):
   `docker compose exec webui python tools/ai_shadow_report.py`

`ai_asks.jsonl` counts how many queries the bot would have sent, also with `AI_MODE=off`. Check it
before choosing a provider, because free plans have low daily limits.
