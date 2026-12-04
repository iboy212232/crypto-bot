# Position Sizing Implementation Plan (Corrected)

## Overview

This plan addresses the configuration mismatch between GUI and runtime, corrects calculation errors, implements intelligent liquidity handling, and ensures the user's intentional TRADE_USD configuration is respected.

**Important**: User intentionally set TRADE_USD=1000 in .env for balanced paper trading. This plan respects that setting while providing a clear path to TRADE_USD=10000 if desired.

## Current State (Corrected)

### Configuration Status
- **.env file**: `TRADE_USD=1000` — **user's intentional setting, do not change secretly**
- **GUI display**: Shows `10000` (may be stale or from different config)
- **Runtime**: Reads `1000` from .env correctly

### Position Sizing Formula (Verified)
```
usd = min(TRADE_USD * risk_mult * alloc_mult, MAX_POSITION_USD)
```
Where `MAX_POSITION_USD=0` triggers fallback: `MAX_POSITION_USD = TRADE_USD * MAX_RISK_MULT`

### Verified Calculations

| Scenario | TRADE_USD | MAX_POS | risk_mult | alloc_mult | usd_before_limit | usd_final | Slippage @liq 6123 |
|----------|-----------|---------|-----------|------------|------------------|-----------|-------------------|
| **S1: Current .env** | 1000 | 2000 | 1.75 | 1.0 | 1750 | 1750 | 58.16% |
| **S2: Desired (if .env changed)** | 10000 | 20000 | 1.75 | 1.0 | 17500 | 17500 | 572.6% |
| **S3: Max affordable @ 10% slippage** | 1000 | N/A | 1.75 | 1.0 | — | **275** | ≤10% |
| **S4: GUI reference only** | 10000 | N/A | N/A | N/A | N/A | N/A | N/A |

**Critical correction**: Previous plan incorrectly stated 10% slippage for 1750 USD position. Actual slippage is **58.16%**. To achieve ≤10% slippage at liq=6123 USD, max position is **275 USD**.

## Required Changes

### 1. Respect User's .env Configuration (Critical)

**Problem**: GUI displays 10000, runtime uses 1000 from .env. User intentionally set 1000.

**Solution**: 
- Clearly indicate in GUI and logs that .env TRADE_USD is the source of truth
- Provide mechanism for user to change to 10000 if desired (with restart warning)
- **Never** silently overwrite .env values

**Changes**:
- `gui/app.py`: Add config source indication showing .env value vs display
- `dex_bot.py`: Add startup log showing actual .env TRADE_USD value
- Documentation: Inform user how to change TRADE_USD if desired

**User instruction to add in GUI/logs**:
```
=== Configuration Source ===
.ENV file TRADE_USD:      1000  ← user's intentional setting
GUI display TRADE_USD:    10000 ← may be stale; actual bot behavior uses 1000
Action: Both values valid - .env controls actual bot behavior
        To use TRADE_USD=10000: edit .env and restart bot
```

### 2. Correct Position Sizing Diagnostics

**Add detailed logging** to `dex_bot.py:_entries()` method showing all components:

**Before** (line ~1135):
```python
risk_mult = self._risk_mult(arm, c, p)
alloc_mult = self._adaptive_allocation_for_arm(arm)
usd = min(TRADE_USD * risk_mult * alloc_mult, MAX_POSITION_USD)
```

**After**:
```python
# === Position Sizing Diagnostics (CORRECTED) ===
traade_usd_base = TRADE_USD  # From .env - user's intentional setting

risk_mult = self._risk_mult(arm, c, p)
# risk_mult: starts at 1.0, +0.5 if conf>=0.8, +0.25 if conf>=0.6, capped at MAX_RISK_MULT

alloc_mult = self._adaptive_allocation_for_arm(arm)
# alloc_mult: 1.0 when PAPER_ADAPTIVE_MODE=false

# KEY CALCULATIONS (all values visible in log)
usd_before_limit = TRADE_USD * risk_mult * alloc_mult
# For TRADE_USD=1000, risk_mult=1.75, alloc_mult=1.0: usd_before_limit = 1750

MAX_POS = TRADE_USD * MAX_RISK_MULT  # fallback when MAX_POSITION_USD=0
# For TRADE_USD=1000: MAX_POS = 2000

usd = min(usd_before_limit, MAX_POS)
# For above example: usd = min(1750, 2000) = 1750

# SLIPPAGE CALCULATION (CORRECTED FORMULA)
slip = BASE_SLIP + 2 * usd / p["liq"]
slip_pct = slip * 100
# For usd=1750, liq=6123: slip = 0.01 + 2*1750/6123 = 0.5816 = 58.16%
# NOT 10% as previously (incorrectly) stated

# DECISION LOGIC
max_acceptable_usd = int((MAX_ENTRY_SLIPPAGE_PCT/100 - BASE_SLIP) * p["liq"] / 2)
# For MAX_ENTRY_SLIPPAGE_PCT=10: max_acceptable_usd = int((0.10-0.01)*6123/2) = 275

log.info(f"[SIZING] BASE_TRADE_USD={traade_usd_base}, risk_mult={risk_mult:.4f}, "
         f"alloc_mult={alloc_mult:.4f}, usd_before_limit={usd_before_limit:.2f}, "
         f"MAX_POSITION_USD={MAX_POS}, usd={usd:.2f}, "
         f"liq={p['liq']:.0f}, slip={slip:.4f} ({slip_pct:.2f}%), "
         f"max_affordable_usd={max_acceptable_usd:.2f} (for slip<={MAX_ENTRY_SLIPPAGE_PCT}%)")

# INTELLIGENT LIQUIDITY HANDLING
if usd > max_acceptable_usd:
    # Proportional reduction instead of immediate rejection
    usd_reduced = max_acceptable_usd
    log.info(f"[LIQUIDITY] Position reduced proportionally: {usd:.2f} -> {usd_reduced:.2f} "
             f"(to keep slippage < {MAX_ENTRY_SLIPPAGE_PCT}% at liq={p['liq']:.0f})")
    usd = usd_reduced
```

**Output example** (corrected):
```
[SIZING] BASE_TRADE_USD=1000, risk_mult=1.7500, alloc_mult=1.0000, 
       usd_before_limit=1750.00, MAX_POSITION_USD=2000, usd=1750.00, 
       liq=6123, slip=0.5816 (58.16%), max_affordable_usd=275.00 (for slip<10%)
[SIZING-REDUCE] Position reduced: 1750.00 -> 275.00 (slippage control)
```

### 3. Intelligent Liquidity Handling (New Feature)

**Design** (as specified in Task 3):

1. Calculate position per configuration
2. Check executability via Jupiter Quote if available
3. If position too large for slippage limits → proportional reduction
4. Re-check quote and constraints
5. Reject only if still unexecutable

**Implementation details**:
- Add `max_acceptable_usd` calculation as shown above
- If `usd > max_acceptable_usd`, reduce to `max_acceptable_usd` and log
- Do NOT increase `MAX_ENTRY_SLIPPAGE_PCT` 
- Do NOT bypass RugCheck or other safety checks
- After reduction, proceed with normal entry logic with reduced position

### 4. Configuration Synchronization (User Education)

**Add startup validation** that shows both values and instructs user:

**Changes to bot startup/log**:
```
=== Position Sizing Config ===
.ENV file:      TRADE_USD=1000, MAX_RISK_MULT=2, MAX_POSITION_USD=0 → fallback 2000
GUI display:    TRADE_USD=10000 (potentially from different session or config)
Current behavior: Bot uses .env values (TRADE_USD=1000)
Action to change: 
  1. Edit .env file 
  2. Change TRADE_USD to desired value (e.g., 10000)
  3. Restart the bot
  4. Bot will then use new TRADE_USD value
```

**Note**: If user does not edit .env, bot continues with TRADE_USD=1000. This respects user's intentional setting.

### 5. Testing

#### Unit Tests (must pass)

| Test | TRADE_USD | risk_mult | Expected usd (max) | Expected slippage @liq6123 |
|------|-----------|-----------|-------------------|---------------------------|
| T1 | 1000 | 1.0 | 1000 | ~32.7% |
| T2 | 1000 | 1.25 | 1250 | ~41.0% |
| T3 | 1000 | 1.5 | 1500 | ~48.6% |
| T4 | 1000 | 1.75 | 1750 | **58.16%** (corrected) |
| T5 | 10000 | 1.0 | 10000 | ~32.7% |
| T6 | 10000 | 1.75 | 17500 | **572.6%** |
| T7 | 1000 | 1.75 | 275 (max for 10% slip) | ≤10% |
| T8 | 1000 | 1.75 | 0 (rejected) | N/A |

**Test T7 is critical**: With TRADE_USD=1000, risk_mult=1.75, and liq=6123, the system should reduce position from 1750 to 275 USD to keep slippage ≤10%, rather than rejecting outright.

#### Integration Tests
- Bot starts with .env TRADE_USD=1000, positions open with correct sizes
- Diagnostics show correct values (58.16% not 10%)
- Liquid handling reduces position proportionally when needed
- Test both scenarios: .env=1000 and .env=10000 (after manual edit)

#### Regression Testing
- Ensure existing strategies still work (positions open with reduced sizes when needed)
- Verify no strategies broken by new diagnostics
- Check that MAX_POSITION_USD fallback still works

## Implementation Phases

### Phase 1: Immediate (Critical - respects .env)
- [ ] Add config source indication in GUI showing .env value
- [ ] Add startup log showing actual .env TRADE_USD and instruction
- [ ] Add corrected slippage diagnostics (58.16% not 10%)
- [ ] Add max_acceptable_usd calculation and proportional reduction
- [ ] Verify all formula calculations correct

### Phase 2: Configuration Education (High)
- [ ] Add startup configuration validation block
- [ ] User instructions on how to change TRADE_USD via .env
- [ ] No secret overwriting of .env values

### Phase 3: Testing (High)
- [ ] Unit tests for all formula combinations (T1-T8)
- [ ] Integration tests with paper trading
- [ ] Test proportional reduction logic
- [ ] Test both .env=1000 and .env=10000 scenarios

### Phase 4: Optional GUI Control (Medium, only if user requests)
- [ ] Add GUI input for TRADE_USD with warning about .env and restart
- [ ] Or: Remove TRADE_USD display from GUI if it causes confusion

## Files Modified

1. `dex_bot.py` - Corrected diagnostics, slippage calculation, proportional reduction, config logging
2. `gui/app.py` - Config source indication, startup validation block
3. `POSITION_SIZING_CONFIG_AUDIT.json` - Already correct, documents current state
4. `POSITION_SIZING_IMPLEMENTATION_PLAN.md` - This corrected plan

## Files Created

1. `POSITION_SIZING_CONFIG_AUDIT.json` - Configuration audit with corrections
2. `POSITION_SIZING_IMPLEMENTATION_PLAN.md` - This implementation plan (corrected)
3. `POSITION_SIZING_IMPLEMENTATION_REPORT.md` - To be created after implementation

## Success Criteria

- [ ] Position sizing logs show corrected slippage calculation (58.16% for 1750 USD @ liq 6123)
- [ ] .env TRADE_USD value clearly indicated as source of truth
- [ ] User can see instructions on how to change TRADE_USD if desired (edit .env + restart)
- [ ] Proportional position reduction works when slippage would exceed limits
- [ ] No arbitrary increases to slippage limits
- [ ] All unit tests pass (T1-T8)
- [ ] No regression in existing paper trading functionality
- [ ] User understands: "Bot uses .env TRADE_USD=1000 intentionally; to change to 10000, edit .env and restart"

## Important Notes

1. **User's intentional setting**: `.env TRADE_USD=1000` is respected. This plan does not change it secretly.

2. **To use TRADE_USD=10000**: User must manually:
   - Edit `.env` file
   - Change `TRADE_USD=1000` to `TRADE_USD=10000`
   - Restart the bot
   
3. **Slippage formula corrected**: 
   - `slip = BASE_SLIP + 2 * usd / liq`
   - For usd=1750, liq=6123: slip = 58.16% (NOT 10%)
   - Max position for ≤10% slippage at liq=6123: 275 USD

4. **Proportional reduction**: Instead of rejecting position 1750 USD at liq 6123 (would give 58% slippage > 10% limit), system now reduces to 275 USD, allowing the transaction to proceed with acceptable slippage.

5. **Adaptive allocation**: Still returns 1.0 when PAPER_ADAPTIVE_MODE=false, no change to that behavior.

---

*Plan corrected on 2026-11-27 to fix slippage calculation error and respect user's intentional .env TRADE_USD=1000 setting.*