# Staged Live Rollout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add shadow-live measurement, a manual first-live runbook, a SOL-denominated stage ladder, and a SOL/USD/EUR panel toggle, without touching the live entry gate.

**Architecture:** Three small new modules (`fx.py`, `shadow.py`, `live_stage.py`) with no dependency on `dex_bot`; `dex_bot.py` and `gui/app.py` get thin hooks. Everything is off/neutral by default (`LIVE_STAGE` unset = today's behaviour).

**Tech Stack:** Python 3, unittest/pytest (tests/ style), `requests`, existing `JupiterQuoteAdapter`, inline-JS GUI.

**Spec:** `docs/superpowers/specs/2026-12-03-staged-live-rollout-design.md`

## Global Constraints

- `live_gate.LIVE_ENTRIES_APPROVED` stays `False`. No task edits `live_gate.py`.
- Live money amounts are SOL; USD/EUR is display-only and never feeds a trading or sizing decision.
- No automatic promotion between stages; no automatic paper→live switch.
- `.env` can only tighten stage caps (effective = min of stage cap and `.env` value).
- Shadow quotes are quote-only (`JupiterQuoteAdapter`: no taker, no signing) and must never block or delay a paper entry/exit.
- Stage-1 caps (user may change): trade 0.02 SOL, max open 1, loss cap 0.05 SOL, drawdown 0.03 SOL. Promotion suggested after 20 clean trades.
- Do not change copy-trading (`COPY_LIVE_ENABLED`).

## Review Focus

- FX API down on first call (no last-known rate): rates are `None`, panel shows "—", never 0.
- EUR missing in the response while USD is present: USD still works, EUR shows "—".
- Shadow file empty, missing, or containing a corrupt line: report and panel card do not crash.
- Quote returns `RATE_LIMITED` / `NO_ROUTE` / raises: paper entry still opens, row is recorded with that status.
- `.env` stage-limit value of `0` or negative, or `LIVE_STAGE` not in the table: invalid env value falls back to the stage cap; unknown stage exits at startup.
- Corrupt/missing stage-state file: bot starts at stage 1, never higher.

---

### Task 1: FX rates module

**Files:**
- Create: `fx.py`
- Test: `tests/test_fx.py`

**Interfaces:**
- Produces: `get_rates(now: float | None = None, http_get=requests.get) -> dict` returning `{"sol_usd": float|None, "sol_eur": float|None, "ts": float|None, "age_sec": float|None, "stale": bool}`; `convert(sol: float, currency: str, rates: dict) -> float | None` (`currency` in `"SOL"|"USD"|"EUR"`, case-insensitive; returns `None` when that rate is missing).

- [ ] **Step 1: Write failing tests** in `tests/test_fx.py`: `test_fetch_parses_usd_and_eur` (fake `http_get` returning `{"solana": {"usd": 150.0, "eur": 140.0}}` → `sol_usd==150.0`, `sol_eur==140.0`, `stale is False`); `test_cache_within_60s` (two calls 30 s apart → fake called once); `test_failure_keeps_last_known_and_marks_age` (second call after 61 s raises → previous rates returned, `age_sec>=61`); `test_stale_after_600s` (`stale is True`); `test_first_call_failure_gives_none` (`sol_usd is None`, `convert(1,"USD",rates) is None`); `test_eur_missing_usd_ok`; `test_convert_sol_identity` (`convert(0.5,"sol",r)==0.5` even when rates are None).
- [ ] **Step 2:** Run `python -m pytest tests/test_fx.py -v`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement `fx.py`.** Module-level cache dict guarded by a lock; URL `https://api.coingecko.com/api/v3/simple/price` with `params={"ids":"solana","vs_currencies":"usd,eur"}`, timeout 10; TTL 60 s, stale threshold 600 s; any exception → keep last-known.
- [ ] **Step 4:** Re-run the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(fx): SOL/USD/EUR rates with cache and last-known fallback`.

### Task 2: Shadow core (rows, storage, summary)

**Files:**
- Create: `shadow.py`
- Test: `tests/test_shadow.py`

**Interfaces:**
- Produces: `SHADOW_FILE` (env `DEX_SHADOW_FILE`, default `dex_shadow.jsonl`); `build_row(kind: str, position_id: str, mint: str, arm: str, sol_amount: float, paper_slip_pct: float, quote: dict | None, error: str | None = None, ts: float | None = None) -> dict` (`kind` is `"entry"` or `"exit"`; row keys: `ts, kind, position_id, mint, arm, sol_amount, paper_slip_pct, status, impact_pct, out_amount, quote_age_ms, gap_pct, error`; `gap_pct = paper_slip_pct - impact_pct` or `None`); `append_row(row: dict, path: str = SHADOW_FILE) -> None`; `load_rows(path: str = SHADOW_FILE) -> list[dict]` (skips corrupt lines, missing file → `[]`); `summarize(rows: list[dict]) -> dict` with `n, no_route, rate_limited, median_gap_pct, p90_gap_pct, share_quote_worse` (share of rows where `impact_pct > paper_slip_pct`).
- Consumes: quote dict from `QuoteResult.to_dict()` (`ml/ml_base/jupiter_quote.py`). The builder maps the real key names for status, price impact (percent), out amount and quote age in one private helper `_quote_fields(quote) -> tuple`; read `_parse_order` to find them.

- [ ] **Step 1: Write failing tests**: `test_build_row_gap` (paper 5.0, impact 8.0 → `gap_pct == -3.0`); `test_build_row_no_quote_records_error` (`quote=None, error="timeout"` → `status=="ERROR"`, `gap_pct is None`); `test_load_rows_skips_corrupt_line` and `test_load_rows_missing_file`; `test_summarize_empty` (all counts 0, medians `None`); `test_summarize_counts` (NO_ROUTE, RATE_LIMITED and OK rows counted; `share_quote_worse` correct).
- [ ] **Step 2:** Run `python -m pytest tests/test_shadow.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `shadow.py`** per the interfaces; `append_row` writes one JSON line with append mode and a module lock.
- [ ] **Step 4:** Re-run. Expected: PASS.
- [ ] **Step 5: Commit** `feat(shadow): row format, storage and summary for paper-vs-quote comparison`.

### Task 3: Shadow wiring and CLI report

**Files:**
- Modify: `dex_bot.py` (after `_ledger_open_paper` succeeds in `_entries`, ~line 1581; paper branch of `_close_position`, ~line 1845; new `Engine._shadow` method)
- Create: `tools/shadow_report.py`
- Test: `tests/test_shadow_wiring.py`

**Interfaces:**
- Consumes: `shadow.build_row`, `shadow.append_row`, `shadow.load_rows`, `shadow.summarize` (Task 2); `JupiterQuoteAdapter.quote(input_mint, output_mint, amount_raw, ...)` and `.exit_quote(output_mint, token_mint, token_amount_raw)`; `SOL_MINT`.
- Produces: `Engine._shadow(kind: str, pos: dict, paper_slip_pct: float) -> None` (never raises, never blocks: runs the quote on a daemon thread); env `SHADOW_ENABLED` (default `true`).

- [ ] **Step 1: Write failing tests**: `test_shadow_disabled_makes_no_call` (`SHADOW_ENABLED=false`); `test_quote_error_still_records_row` (fake adapter raises → a row with `status=="ERROR"` is appended); `test_paper_entry_not_blocked_when_shadow_raises` (call `_shadow` with an adapter that raises synchronously in thread start; assert no exception reaches the caller); `test_entry_quotes_sol_target` (fake adapter receives `SOL_MINT` → `pos["mint"]` with `amount_raw == int(sol_target * 1e9)`). Join the thread in tests via a returned/stored handle or by patching the thread factory.
- [ ] **Step 2:** Run `python -m pytest tests/test_shadow_wiring.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `Engine._shadow` (lazily creates one shared `JupiterQuoteAdapter`, same pattern as `_copy_quote_client`; entry quote = `sol_target` SOL → token; exit quote = `exit_quote(SOL_MINT, mint, real_qty_raw)` only when the position carries a raw token amount, otherwise skip the exit row; `paper_slip_pct = slip*100` using the slip already computed at entry/exit). Hook both call sites for paper positions only (not `pos["real"]`).
- [ ] **Step 4:** Implement `tools/shadow_report.py` printing `summarize(load_rows())` as plain text (counts, median/p90 gap, share worse, and a one-line verdict: "paper looks optimistic" when `share_quote_worse > 0.5`). Run `python tools/shadow_report.py` on an empty file; expected: prints zeros without error.
- [ ] **Step 5:** Run `python -m pytest tests/test_shadow_wiring.py tests/test_shadow.py -v`. Expected: PASS.
- [ ] **Step 6: Commit** `feat(shadow): record real Jupiter quote beside each paper entry/exit`.

### Task 4: Stage ladder module

**Files:**
- Create: `live_stage.py`
- Test: `tests/test_live_stage.py`

**Interfaces:**
- Produces: `StageCaps = namedtuple("StageCaps", "trade_sol max_open loss_sol drawdown_sol")`; `STAGES: dict[int, StageCaps]` = `{1: (0.02, 1, 0.05, 0.03), 2: (0.05, 1, 0.10, 0.06), 3: (0.05, 2, 0.15, 0.10)}`; `effective_limits(stage: int, env: StageCaps) -> StageCaps` (raises `ValueError` for unknown stage; per field `min(stage, env)`, but an env value `<= 0` or `None` yields the stage cap); `class StageState(path: str)` with attributes `stage: int`, `clean_streak: int`, `history: list`, and methods `record_trade(clean: bool) -> None`, `promotion_suggested(n: int = 20) -> bool`, `confirm_promotion() -> bool` (raises nothing; returns `False` at the top stage or when not suggested), `demote(reason: str) -> None` (stage−1, floor 1, resets streak, appends to `history`), `save() -> None`. Loading a missing/corrupt file yields stage 1.

- [ ] **Step 1: Write failing tests**: `test_effective_limits_min` (env looser than stage → stage wins; env tighter → env wins); `test_env_zero_falls_back_to_stage_cap`; `test_unknown_stage_raises`; `test_streak_resets_on_unclean_trade`; `test_promotion_suggested_after_n_clean` (20 clean → True, 19 → False); `test_confirm_promotion_moves_up_and_resets` and `test_confirm_when_not_suggested_is_noop`; `test_demote_floor_at_1`; `test_corrupt_file_starts_at_stage_1`; `test_state_roundtrip` (save, reload, same stage/streak).
- [ ] **Step 2:** Run `python -m pytest tests/test_live_stage.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `live_stage.py`**; `save()` writes to a temp file then `os.replace`.
- [ ] **Step 4:** Re-run. Expected: PASS.
- [ ] **Step 5: Commit** `feat(live): stage ladder with min() caps, suggest-only promotion and demotion`.

### Task 5: Stage wiring in the engine

**Files:**
- Modify: `dex_bot.py` (config block ~lines 137–157; `_enforce_limits` ~2388; `_live_sell` close paths ~2150–2210; `.env.example`)
- Test: `tests/test_live_stage_wiring.py`

**Interfaces:**
- Consumes: `live_stage.STAGES`, `effective_limits`, `StageState` (Task 4).
- Produces: env `LIVE_STAGE` (empty/`0` = ladder off, behaviour unchanged), `DEX_LIVE_STAGE_FILE` (default `dex_live_stage.json` next to the state file); `_apply_stage() -> None` reassigning the module globals `TRADE_SOL`, `LIVE_MAX_OPEN`, `MAX_LIVE_LOSS_SOL`, `MAX_LIVE_DRAWDOWN_SOL` and recomputing `MAX_POOL_EXPOSURE_SOL`'s default when it was not set explicitly in env.

- [ ] **Step 1: Write failing tests**: `test_ladder_off_leaves_limits_unchanged`; `test_stage_1_applies_caps` (env looser than stage-1 → globals equal stage-1 values); `test_unknown_stage_exits_at_startup` (`SystemExit`); `test_unresolved_sell_demotes`; `test_hard_limit_breach_demotes`; `test_clean_live_close_records_clean_trade` and `test_unclean_close_resets_streak` (clean = sell succeeded, no `live_review`, no `sell_unresolved`). Use existing helpers in `tests/live_helpers.py`.
- [ ] **Step 2:** Run `python -m pytest tests/test_live_stage_wiring.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Parse `LIVE_STAGE` after the existing `LIVE_MODE` validation; call `_apply_stage()` at import and again after any demote/promotion. Call `state.record_trade(clean)` where a live position finishes, and `state.demote(reason)` in `_enforce_limits` on a breach and when a sell becomes unresolved. Promotion is never called from the engine. Log each stage change at WARNING. Document `LIVE_STAGE`, `DEX_LIVE_STAGE_FILE`, `SHADOW_ENABLED`, `DEX_SHADOW_FILE` in `.env.example`.
- [ ] **Step 4:** Run `python -m pytest tests/test_live_stage_wiring.py tests/test_live_gate.py tests/test_live_balance_and_exit.py -v`. Expected: PASS (existing live tests unchanged).
- [ ] **Step 5: Commit** `feat(live): apply LIVE_STAGE caps, record clean trades, demote on breach`.

### Task 6: Panel API and currency toggle

**Files:**
- Modify: `gui/app.py` (new `_fx_payload`, `_shadow_payload`, `_stage_payload`; routes `/api/fx`, `/api/shadow`; `state_json` gains `stage`; inline JS)
- Test: `tests/test_gui_stage_fx.py`

**Interfaces:**
- Consumes: `fx.get_rates`, `shadow.load_rows`, `shadow.summarize`, `live_stage.StageState`.
- Produces: `_fx_payload() -> dict` (= `get_rates()`); `_shadow_payload() -> dict` (= `summarize(load_rows())` plus `recent: last 20 rows`); `_stage_payload() -> dict` (`enabled, stage, caps (StageCaps as dict), clean_streak, promotion_suggested`). JS helper `fmtMoney(sol)` returning a string in the selected currency (`SOL` / `USD` / `EUR`, stored in `localStorage["cur"]`), `"—"` when the rate is `null`, plus a "rate age" note and a visible stale marker when `stale` is true.

- [ ] **Step 1: Write failing tests**: `test_fx_payload_passthrough` (patch `fx.get_rates`); `test_shadow_payload_empty_file`; `test_stage_payload_disabled_when_ladder_off`; `test_stage_payload_reports_suggestion`.
- [ ] **Step 2:** Run `python -m pytest tests/test_gui_stage_fx.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the payload functions and routes (read-only GET, no POST for promotion yet). In the JS, find every place a live SOL amount is rendered (grep `sol_in`, `sol_out`, `pnl_sol`, `live_net`, and the limit display) and route it through `fmtMoney`; add a three-button selector in the header; the choice survives reloads. Add a Stage card (stage, caps in the chosen currency, clean streak, "promotion suggested" text only) and a Shadow card (counts, median/p90 gap, share where the quote is worse).
- [ ] **Step 4:** Re-run the tests, then start the panel with `preview_start`, load it, and confirm in the browser: toggle changes amounts, reload keeps the choice, no console errors, and with the network blocked the amounts show "—".
- [ ] **Step 5: Commit** `feat(gui): SOL/USD/EUR toggle, stage card and shadow card`.

### Task 7: Promotion confirm action

**Files:**
- Modify: `gui/app.py` (POST `/api/stage/promote`), reuse the existing `action()` JS helper (sends `X-GUI: 1`)
- Test: `tests/test_gui_stage_fx.py`

**Interfaces:**
- Consumes: `StageState.promotion_suggested`, `StageState.confirm_promotion`.
- Produces: `POST /api/stage/promote` → `{"ok": bool, "stage": int}`; it takes effect on the next bot start (the GUI is a separate process), and the response says so.

- [ ] **Step 1: Write failing tests**: `test_promote_requires_gui_header` (reuse the pattern in `tests/test_gui_auth.py`); `test_promote_noop_when_not_suggested`; `test_promote_moves_stage_when_suggested`.
- [ ] **Step 2:** Run the new tests. Expected: FAIL.
- [ ] **Step 3: Implement** the route and a "Confirm promotion" button visible only when `promotion_suggested`.
- [ ] **Step 4:** Run `python -m pytest tests/test_gui_stage_fx.py tests/test_gui_auth.py -v`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(gui): confirm stage promotion from the panel`.

### Task 8: Runbook and full verification

**Files:**
- Create: `docs/LIVE_ROLLOUT_RUNBOOK.md`

- [ ] **Step 1: Write the runbook**: (1) run `quote` mode with shadow for at least a week and read `tools/shadow_report.py`; stop if `share_quote_worse > 0.5`; (2) `python live_check.py` with a small funded wallet; (3) stage-1 `.env` values (`LIVE_MODE=live`, `LIVE_CONFIRM=YES`, `LIVE_STAGE=1`, `LIVE_ARM=<one arm>`); (4) the manual edit of `live_gate.LIVE_ENTRIES_APPROVED` is the user's decision, with a note on what to review first; (5) how promotion suggestions appear and how to confirm; (6) how to turn everything back off.
- [ ] **Step 2: Run the whole suite**: `python -m pytest tests -q`. Expected: all pass, and `live_gate.LIVE_ENTRIES_APPROVED` is still `False` (`git diff live_gate.py` is empty).
- [ ] **Step 3: Commit** `docs: staged live rollout runbook`.

---

## Self-review notes

- Spec coverage: shadow (Tasks 2–3), manual run (Task 8), ladder (Tasks 4–5, 7), panel currency (Task 6), gate untouched (Global Constraints, Task 8 step 2).
- Known limit: shadow compares modelled slippage with quote price impact; a USD/SOL absolute price comparison is not in scope (needs token decimals from the quote). Upgrade if the impact comparison proves insufficient.
- Shadow quotes use `sol_target` (what live would send), not the paper USD size; paper USD size is much larger, so the gap measures "would live at its real size have fared better or worse than paper's model", not paper's own size.
