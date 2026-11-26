# Issue #1: Live risk limits reset on restart, and failed exits mis-account positions

Source: http://tailscale-ip:3000/vibecoding/cryptobot/issues/1

## Summary
Review of the live-money path in `dex_bot.py`. Paper scanning is mostly consistent. These bugs affect real SOL: the kill switch, forced exits, and sell size.

## 1. Loss limits do not survive a restart
`day_loss`, `halted`, and `live_peak` existed only in memory. `_save` / `_load` now persist them (plus `day`).
Limity netto i drawdown pozostają zatrzaśnięte po północy i restarcie aż do
świadomego resetu (`halt_reasons`); dzienny halt wygasa z końcem dnia.

## 2. A live position with no tokens is never closed during a forced exit
`_close_all_live` now treats a zero token balance like `_manage_live` (via `_live_missing`), booking the loss and freeing the slot. `_live_missing` also updates `day_loss` and writes `dex_live_trades.csv`. Ambiguous on-chain sells are reconciled via SOL balance delta in `_live_sell`.

## 3. A recovered buy can sell tokens that were already in the wallet
Recovery path now stores `real_qty = bal - before`.

## 4. Zero sells skips the honeypot filter
`cheap_ok` now rejects `sells == 0` for GeckoTerminal pools (honeypot), while keeping the GMGN exemption.

## Also
Trailing stop can now fire: trailing condition is evaluated before the take-profit exit in both `_manage` and `_manage_live`.
P&L w `_live_sell` jest naliczany dopiero po zapisie wiersza transakcji, co
zapobiega podwójnemu naliczeniu przy błędzie zapisu.
