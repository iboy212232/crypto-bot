# Safe Shadow ML Specification

## Goal

Make ML learn from newly completed paper trades and evaluate decision-time predictions automatically, without allowing ML to influence paper or live trading decisions.

## Requirements

- Continue recording only real decision-time features and final paper-trade outcomes; never synthesize missing legacy features.
- Record an optional shadow prediction for each paper decision when a compatible research candidate is available. Link it to the decision and candidate, then compare it with the eventual labeled outcome.
- Automatically attempt model training after the labeled dataset reaches the existing minimum of 100 rows and 50 distinct mints, and thereafter when enough new labeled examples have accumulated.
- Preserve the chronological, mint-disjoint holdout and baseline-MAE acceptance gate. Save passing models as research candidates only; never auto-deploy or replace a trading model.
- Shadow inference and training failures must be logged and must not affect entry authorization, position sizing, or paper/live execution.
- LIVE trades must not be labeled as paper outcomes or drive candidate training.
- Expose enough counts to report labeled examples, distinct mints, and the remaining training-data gap.

## Non-goals

- No ML entry veto, position sizing, strategy selection, or LIVE trade influence.
- No backfilling archived/legacy CSV rows.
- No guarantee of improved returns; candidates are evaluated research artifacts, not proof of future performance.
- ML completion does not block the user's requested temporary sell-rule adjustment.

## Temporary Sell-Rule Adjustment

- Treat each strategy's existing `tp` threshold as an immediate take-profit exit once observed, rather than only enabling trailing after a high-water mark.
- Apply the same rule to paper prices and the executable Jupiter quote used for LIVE position management.
- Temporary settings: `momentum_fast` TP 10%, trail 5%, SL 10%, max hold 15 min; `momentum_slow` TP 12%, trail 6%, SL 12%, max hold 15 min; `dip_after_pump` TP 8%, trail 4%, SL 10%, max hold 15 min; `buy_flow` TP 10%, trail 5%, SL 10%, max hold 15 min.
- Keep liquidity-collapse behavior unchanged. Revisit all sell thresholds with the user after the ML shadow lifecycle is running end-to-end.
- This change cannot guarantee a positive realized net return: fees, slippage, and price movement between observations may reduce proceeds.

## Acceptance

- Tests prove shadow prediction writes and eventual evaluation are linked to the correct decision/candidate.
- Tests prove automatic training waits for data gates and that rejected candidates are never selected for shadow inference.
- Tests prove errors in shadow prediction/training do not prevent entry capture or outcome labeling.
- Tests prove LIVE positions do not enter this paper-learning path.
