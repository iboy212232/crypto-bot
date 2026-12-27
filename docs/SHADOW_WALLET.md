# SHADOW LIVE in the dashboard

This mode uses the PAPER position opening events. The dex_bot.py process keeps
a separate wallet of 0.1 virtual SOL per strategy. Closing the card does not
stop the work. The wallets require a running bot in quote mode and
SHADOW_ENABLED=true. A new database starts the simulation by default. The file
shadow_wallet.sqlite3 sits next to DEX_STATE_FILE and needs a persistent volume.

## Controls

- In the Shadow tab choose PAPER or pause to stop further simulated
  entries. Open positions are still monitored. SHADOW LIVE resumes
  accepting new signals. Regular PAPER trades and the earlier
  dex_shadow.jsonl log work independently.
- Saving limits modifies the SHADOW wallets only. Each has a single
  position. Daily limits sum gross losses by the server local date.
  The total limit and the drawdown from the peak apply to the balance after closing.
- LIVE opens a wizard or a preview. The L3 gate stays closed. The emergency
  button in authenticated LIVE mode creates live_buys.stop next to the state
  file. It blocks new SOL purchases through Jupiter, leaves sales in place
  and does not undo orders that were already sent. After checking the state the operator can
  remove this marker by hand on the host. The dashboard does not allow lifting it.
- In the ntfy Settings the SHADOW events about trades and about problems can be
  muted separately. A gap in exit quotes raises an alarm
  after the third failure. Delivery depends on the ntfy configuration.

## Interpretation

On entry we fetch two Jupiter quotes without a key. The cost limit is
500 bp by default (5% of the purchase amount), 800 bp at most. We compare it with
the larger of two amounts — the loss on an immediate exit and the sum of the model
costs. A 10% limit on the price impact of the purchase also applies. The default purchase is
0.005 SOL with a reserve of 0.02 SOL. Old positions keep the previous model.

### Settlement

- Gross is estimated after the route costs contained in the quote. The sell quote
  concerns the quantity bought after slippage. To compute gross we scale it
  linearly to the quantity before slippage. This is an approximation with changing liquidity.
  The feeBps rates are informational. We do not subtract them a second time.
- Net = gross minus slippage on both sides (30 bp each by default),
  network fees, the modelled ATA closing, possible tips and failed attempts.
  The delay (1500 ms) affects the price, with no extra deduction. After an
  exit signal we fetch a new quote. On an error we keep the sell reason
  and retry the quote in the next round.
- Positive signature and priority fees are taken from the quote. Without them
  we assume one signature at 5000 lamports and a priority from the 75th percentile
  of a getRecentPrioritizationFees sample for the latest slots, with no account filter.
  The estimate is the rate in micro-lamports multiplied by a 250,000 CU budget,
  divided by a million and rounded up. The sample is valid for 30 s.
  On an RPC failure we fall back to 0.00001 SOL per side (at least the signature cost).
- By default we assume a new token account, a full sale and a separate closing
  for 5000 lamports. The deposit from the quote or getMinimumBalanceForRentExemption
  for a standard 165-byte account reduces the free funds until closing.
  Missing data blocks the entry. Token-2022 extensions may need a different
  amount. Choosing ATA=0 simulates owning the account before the purchase.
- The Jito tip and the number of failed attempts are zero by default. An attempt costs
  as much as the signature and the sell priority. These are scenarios for tests,
  with no transactions sent and no network confirmations.

The process checks every open position about 10 s after the last round,
depending on the API limits and delays. The exit takes into account TP, SL, a trailing stop
from the positive peak, the position loss limit and the strategy time. A missing quote
leaves the position open at the last price. After a restart the process resumes
monitoring. It does not reconstruct missed signals or prices from the downtime.

The report shows the active simulation time based on the process signals.
Gaps longer than a minute are not counted. The results are the total history
of the wallet, also across limit changes. The goals of 168 h and 100 closes per
strategy serve manual review. ML measures sign accuracy and the mean
forecast error in percentage points only for positions with a forecast.
The evaluation concerns signals admitted by PAPER. It does not start LIVE.
