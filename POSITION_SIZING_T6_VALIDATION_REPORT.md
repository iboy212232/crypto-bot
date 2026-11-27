# Position Sizing T6 Validation Report

**Date**: 2026-11-27  
**Project**: CryptoBot  
**Goal**: Validate zero/negative position size handling in Position Sizing  

---

## Changed Files

### 1. `dex_bot.py` — Position Sizing Logic (`_entries()` method)

**Location**: Lines 1152-1158 (new validation check added after `usd` calculation, before slippage validation)

**Change**: Added a zero/negative usd check immediately after usd is computed (`usd = min(usd_before_limit, MAX_POS)`) and before the slippage calculation and `self.pos` write.

```python
# --- ZERO/VALIDATION CHECK: usd must be positive before slippage validation ---
# If usd is zero or negative, reject the entry before slippage calculation
# and before writing to self.pos. This preserves separation of Paper/Live.
if usd <= 0:
    log.info(f"[SIZING-REJECT] Zero/negative position size usd={usd:.2f} for [{arm}] {p['name']}: odrzucono za zerowy/ujemny rozmiar pozycji")
    self.done.add(key)
    continue
# -----------------------------------------------------------
```

**Behavior**:
- If `usd <= 0` after position sizing calculation, the entry is **rejected** immediately
- `self.done.add(key)` marks the pool/arm as processed, preventing re-entry
- `continue` skips the slippage calculation, re-verification, and `self.pos` write
- This ensures zero/negative positions are never stored in `self.pos`

### 2. `test_position_sizing.py` — Updated Tests

**T6** (`test_slippage_formula_t6_zero_usd`): Changed expected decision from `ACCEPT` to `REJECT` for usd=0

**T6b** (`test_slippage_formula_t6_negative_usd`): New test added for usd=-1, expecting `REJECT`

Both tests now pass with the new validation logic.

---

## Test Results

All 9 tests pass (T1-T8 + T6b):

| Test | Scenario | Expected | Result |
|------|----------|----------|--------|
| **T1** | usd=1750, liq=6123 → REDUCE then ACCEPT | ACCEPT after reduction | PASS |
| **T2** | usd=275, liq=6123 → ACCEPT | ACCEPT | PASS |
| **T3** | usd=17500, liq=6123 → REDUCE then ACCEPT | ACCEPT after reduction | PASS |
| **T4** | usd=100, liq=100000 → ACCEPT | ACCEPT | PASS |
| **T5** | usd=1000, liq=1000 → REDUCE then ACCEPT (boundary 10%) | ACCEPT on boundary | PASS |
| **T6** | usd=0, liq=6123 → **REJECT** (was ACCEPT) | REJECT | PASS |
| **T6b** | usd=-1, liq=6123 → **REJECT** (new) | REJECT | PASS |
| **T7** | usd=100, liq=0 → division by zero handling | passes exception | PASS |
| **T8** | no double multiplier after reduction | no double counting | PASS |

**Summary**: 9 passed, 0 failed

---

## Production Code Verification

The following scenarios were verified against the production code in `dex_bot.py` _entries() method:

| usd | liq | Expected Behavior | Production Code Outcome |
|-----|-----|-------------------|------------------------|
| 0 | 6123 | REJECT (zero position) | ✅ REJECT via `if usd <= 0` check; `self.pos` NOT written |
| -1 | 6123 | REJECT (negative amount) | ✅ REJECT via `if usd <= 0` check; `self.pos` NOT written |
| 0.01 | 6123 | ACCEPT (per existing minimum) | ✅ Proceeds through normal slippage logic |
| 45 | 6123 | ACCEPT (within limit) | ✅ Proceeds through normal slippage logic |
| 275 | 6123 | ACCEPT (at 10% slippage limit) | ✅ Proceeds through normal slippage logic |

**Key verification**: The `if usd <= 0` check runs BEFORE slippage validation (line 1161) and BEFORE `self.pos` write (line 1235), exactly as required by the constraint: "Przed walidacją slippage i przed zapisem pozycji do `self.pos` sprawdzaj, czy końcowa kwota zlecenia jest dodatnia i prawidłowa."

---

## T1–T5 Preserved Functionality

All existing tests T1-T5 continue to pass with unchanged behavior:

- **T1** (1750 USD at liq=6123): Position reduced from 1750 → 275 USD, then ACCEPT (slippage 9.98% ≤ 10%)
- **T2** (275 USD at liq=6123): ACCEPT without reduction (slippage 9.98% ≤ 10%)
- **T3** (17500 USD at liq=6123): Position reduced from 17500 → 275 USD, then ACCEPT
- **T4** (100 USD at liq=100000): ACCEPT (slippage 1.2% ≤ 10%)
- **T5** (1000 USD at liq=1000): Reduced to 45 USD, ACCEPT at boundary slippage 10.0%

No changes were made to the slippage formula, MAX_ENTRY_SLIPPAGE_PCT, reduction logic, or any configuration.

---

## Configuration and Live Trading Verification

- **.env file**: **NOT modified** — no changes to TRADE_USD, MAX_RISK_MULT, MAX_ENTRY_SLIPPAGE_PCT, or any other settings
- **Live Trading**: **NOT modified** — the `if usd <= 0` check applies uniformly; LIVE_MODE logic remains intact
- **Paper/Live separation**: Preserved — the rejection happens before any mode-specific logic (Jupiter quote, adaptive allocation, etc.)

---

## Summary

The T6 validation successfully implements zero/negative position size rejection in the Position Sizing logic:

✅ Zero usd (0 USD) → REJECT, `self.pos` not written  
✅ Negative usd (-1 USD) → REJECT, `self.pos` not written  
✅ Positive usd (0.01 USD and above) → proceeds through existing logic unchanged  
✅ T1–T5 all pass with previous behavior  
✅ No configuration changes  
✅ No Live Trading changes  
✅ Proper separation of Paper/Live modes preserved  

**Report generated**: 2026-11-27