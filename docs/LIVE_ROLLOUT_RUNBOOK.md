# Live rollout runbook (staged, SOL)

Design: `docs/superpowers/specs/2026-12-03-staged-live-rollout-design.md`.
Do the steps in order. Do not skip ahead.

## 1. Shadow week (no wallet, no signing)
- `LIVE_MODE=quote`, `SHADOW_ENABLED=true` (default). Each paper entry also stores a real Jupiter quote
  for the SOL size live would send, in `dex_shadow.jsonl`.
- Read it: `python tools/shadow_report.py` (or the "Shadow" card in the panel).
- Stop if "quote worse than paper" is above 50%: paper results are too optimistic to trust.
- Known limit: entries only (no exit quotes), and it compares slippage/impact, not absolute price.

## 2. Preflight with a small wallet
- In Docker the panel supervises the bot in the same service. Use
  `docker compose exec webui python live_check.py` without `--trade`.
  The command reads the .env next to DEX_STATE_FILE unless ENV_FILE is set.
  Compose sets LIVE_MODE=off (quote) by default and overrides the file on startup.
- Check the LIVE readiness card in Overview. Protect the panel with GUI_AUTH_TOKEN
  before configuring a wallet. The checklist does not check balances or sign swaps.
- Fund a fresh wallet with a small amount you can afford to lose entirely.
- `python live_check.py` and fix every red line.

## 3. Stage-1 settings (`.env`)
```
LIVE_MODE=live
LIVE_CONFIRM=YES
LIVE_STAGE=1          # turns the ladder on; the current stage is read from dex_live_stage.json (starts at 1)
LIVE_ARM=<one arm>    # a single arm only
```
Stage caps (SOL): stage 1 = 0.02 base size, 1 open, loss 0.05, drawdown 0.03.
Check MAX_RISK_MULT because it can increase the actual order above the base size.
For a 0.005 SOL ceiling, use TRADE_SOL=0.005, MAX_RISK_MULT=1,
MAX_POOL_EXPOSURE_SOL=0.005 and MAX_GLOBAL_EXPOSURE_SOL=0.005.
Edit `live_stage.STAGES` to change the numbers.

## 4. Open the gate yourself
New live entries are blocked by `live_gate.LIVE_ENTRIES_APPROVED = False` and nothing in the ladder changes it.
When steps 1-3 look good, set it to `True` in `live_gate.py` yourself. Revert it to switch new entries off.

## 5. Promotion
After 20 clean live trades (sell succeeded first try, no review state) the panel's "LIVE stage" card shows
"Confirm promotion". Confirming writes the new stage to `dex_live_stage.json`; it applies at the next bot restart.
A hard limit, an ambiguous/failed sell or a review state demotes one stage automatically.

## 6. Turning it off
Set `LIVE_ENTRIES_APPROVED = False` and rebuild/restart in live mode to keep managing exits.
Only switch to quote after reconciling and closing real positions. Quote disables real exits.

Panel currency (SOL/USD/EUR) is display-only; rates come from CoinGecko and are marked stale after 10 minutes.
