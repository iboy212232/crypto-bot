# Staged live rollout (shadow, then manual ramp, then stage ladder) – design

Date: 2026-12-03 · Status: draft, awaiting approval

## Intent
Start real trading slowly and without surprises. Paper results are USD-sized
($10–$1000 trades, up to 58% modelled slippage on thin pools), while live limits
are in SOL. Before real money moves we want (1) measured proof of how far paper
fills are from real executable quotes, (2) a small, hand-controlled first live
run, and (3) a ladder that raises limits only as results justify it.
Live money is denominated in **SOL**. The panel can show any amount as SOL, USD or EUR.

## Goals
- C – Shadow-live: in `quote` mode, for every paper entry/exit record the real Jupiter
  executable quote next to the paper fill, and report the gap (price, impact, out-amount).
  No wallet, no signing.
- A – Manual first live run: documented checklist using the existing `live_check.py`
  and existing switches (`LIVE_MODE`, `LIVE_CONFIRM`, `LIVE_ARM`, `LIVE_MAX_OPEN`,
  `MAX_LIVE_LOSS_SOL`, `MAX_LIVE_DRAWDOWN_SOL`, `LIVE_MIN_SOL`). Almost no new code.
- B – Stage ladder: `LIVE_STAGE` (1..N) maps to preset SOL caps (trade size, max open,
  loss cap, drawdown cap). Bot may *suggest* promotion after N clean live trades; the
  user confirms. A breach demotes automatically and logs why.
- Panel: a currency selector (SOL / USD / EUR) applied to live balances, P&L, limits,
  and the shadow-vs-paper report.

## Non-goals / anti-goals
- No automatic promotion, ever. No automatic switch paper → live.
- Nothing may weaken existing kill switches, RugCheck, or the live-position management.
- Currency conversion is display-only: it never feeds a trading or sizing decision.
- A "success" that quietly raises limits, or hides a failed sell, is a failure.
- Not changing copy-trading (`COPY_LIVE_ENABLED`) in this work.

## Constraints found in the code
- `live_gate.py` hard-blocks NEW live entries (`LIVE_ENTRIES_APPROVED = False`),
  deliberately not overridable by env or `.env`. Selling/managing existing positions
  is unaffected. **I will not flip it.** Stage A/B code is built behind it; turning it
  on is the user's own one-line edit after reviewing shadow results.
- Entry sizing is USD-based (`TRADE_USD`, `MAX_POSITION_USD`, slippage formula
  `0.01 + 2*usd/liq`); live uses `TRADE_SOL`. The builder must define one explicit
  USD→SOL translation for live entries, using the live SOL price, and confirm the
  slippage limit still applies at the SOL size actually sent.
- `dex_bot.py` already fetches `sol_price_usd` from CoinGecko (~line 695). Reuse that
  call; extend to also request EUR (`simple/price?ids=solana&vs_currencies=usd,eur`).
- GUI is a single `gui/app.py` with `/api/*` routes and inline JS.

## Approaches considered
1. Config-only ramp: no enforcement, depends on discipline.
2. Stage ladder in code: enforced and logged, more code.
3. Shadow-live first: measures the paper/real gap, does not test signing.
**Chosen by the user: 3, then 1, then 2** (shadow → manual → ladder), in SOL, with a
USD/EUR panel. Reason: the gap measurement decides whether paper results can be trusted
at all, and stages 1–2 only matter if they can.

## Design
**Shadow (C).** At paper entry and exit in quote mode, ask the existing Jupiter quote
client for a buy/sell quote of the same size; store `paper_price`, `quote_price`,
`price_impact`, `out_amount`, `quote_age_ms` on the trade record (ledger/CSV, whichever
the paper row already uses). Add a report (CLI in `tools/` + panel card): median/p90 gap,
share of trades where quote impact exceeded the paper assumption, trades with no route.

**Manual run (A).** `docs/` checklist: shadow review → `live_check.py` → fund a small
wallet → stage-1 caps → flip the gate yourself → watch first N trades. Includes the
exact `.env` values for stage 1.

**Ladder (B).** `LIVE_STAGE` table in one small module (proposed, user to set numbers):

| Stage | Trade (SOL) | Max open | Loss cap (SOL) | Drawdown (SOL) |
|-------|-------------|----------|----------------|----------------|
| 1 | 0.02 | 1 | 0.05 | 0.03 |
| 2 | 0.05 | 1 | 0.10 | 0.06 |
| 3 | 0.05 | 2 | 0.15 | 0.10 |

Effective limit = min(stage cap, explicit `.env` value), so `.env` can only tighten.
Promotion suggestion needs N consecutive clean trades (sell succeeded, realised slippage
within expected range, no reconcile errors). State persists across restarts.

**Currency panel.** `/api/fx` returns `{sol_usd, sol_eur, ts}` (cached ~60 s, last-known
value kept with its age if the API fails). Panel: SOL / USD / EUR toggle, choice stored
in the browser; every live amount keeps SOL as the source value and shows the converted
value plus a small "rate age" note. Stale >10 min is shown visibly.

## Left to the builder
Exact record fields and file for shadow data; report layout; where `LIVE_STAGE` state is
stored; test list (stage cap min() logic, demotion, fx fallback, SOL translation).

## Decisions needed from the user
1. Stage-1 numbers above are my guesses; give your own max loss for week one.
2. N for "clean trades" before a promotion is suggested (I propose 20).
