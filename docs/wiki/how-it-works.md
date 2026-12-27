# How the bot works

[← wiki](README.md)

```text
new pools → cheap filters → token safety → 4 strategies → position → exit → report and memory
```

The bot is **not a sniper**: it sees new pools every `SCAN_SEC` (150 s), so part of the move has already happened.

## 1. Scan

Pools from GeckoTerminal and DexScreener, deduplicated. At most `MAX_WATCH` (100) are watched,
with priority for pools that have an open position and the highest liquidity.

## 2. Cheap filters

- liquidity ≥ `MIN_LIQ`,
- age between `MIN_AGE_MIN` and `MAX_AGE_H`,
- at least 3 sells in 5 minutes (no sells is a typical honeypot),
- at least 5 buyers in 5 minutes, if the source reports it,
- price greater than zero.

## 3. Token safety

1. Mint data from RPC: reject on an active mint or freeze authority, and on Token-2022 extensions
   (transfer fee, permanent delegate, transfer hook, non-transferable, default state).
2. RugCheck: reject on `danger` level risk. No response also blocks entry
   (`REQUIRE_RUGCHECK=true`), and the bot retries.
3. Optional X/Twitter check (`X_VERIFY_REQUIRED`): account age, followers, posts.
4. At entry: a Jupiter quote and a "buy and immediately sell" test (`ROUNDTRIP_MIN`).

No filter guarantees safety. A token can pass everything and still drop 100%.

## 4. Strategies (arms)

| Arm | Entry | Target | Trailing | Stop |
|---|---|---|---|---|
| `momentum_fast` | 5 min ≥ +5%, 1 h ≥ +10%, more buys than sells | +10% | 5% | -10% |
| `momentum_slow` | 5 min ≥ +3%, 1 h ≥ +25%, more buys than sells | +12% | 6% | -12% |
| `dip_after_pump` | 1 h ≥ +30%, 5 min from -20% to -8%, buys ≥ 0.7 of sells | +8% | 4% | -10% |
| `buy_flow` | ≥ 25 buyers, buy/sell ≥ 1.8, 5 min positive | +10% | 5% | -10% |

Every position lives at most 15 minutes. A pool gets one round of entries (several matching arms
can enter at once). At most `MAX_OPEN_PER_ARM` (10) positions per arm. Definitions: `ARMS`
and `entry_signal` in `dex_bot.py`.

## 5. Position size (paper)

`TRADE_USD × risk multiplier × allocation`, then in order:

1. the `MAX_POSITION_USD` limit (when 0: `TRADE_USD × MAX_RISK_MULT`),
2. no more than the free funds of the demo wallet,
3. reduced so that modelled slippage does not exceed `MAX_ENTRY_SLIPPAGE_PCT`,
4. below 1 USD no position is opened.

The risk multiplier starts at 1.0 and grows with high liquidity, a strong signal, buyer dominance,
a good history in memory and (only with `AI_MODE=veto`) model confidence. The cap is `MAX_RISK_MULT`.

## 6. Exits (paper)

Checked in this order:

1. **liq-collapse** — liquidity fell below half of the entry level,
2. **stop**,
3. **trailing** — price reached the target and pulled back from the peak,
4. **target**,
5. **time** — 15 minutes.

Prices of open positions refresh every `POSITION_TICK_SEC` (2 s).

Cost model: slippage `1% + 2 × position / liquidity`, a 0.5% fee per side, and an extra 50% penalty
on liq-collapse. A price above 50× the entry is treated as a bad reading and skipped.
The `[GAP]` log line shows how much worse the actual exit was than the stop.

## 7. Report and champion

Every `REPORT_SEC` (10 min):

```text
RAPORT | obserwowane: 20 | otwarte: 3 | champion: momentum_fast
  momentum_fast   n=31 win=55% śr=+4.2% med=+1.8% najgorsza=-10%
```

(Log output is currently in Polish: `obserwowane` = watched, `otwarte` = open, `śr` = mean,
`najgorsza` = worst.) Computed from the arm's last 60 trades. The **champion** needs at least
30 trades, a positive mean and a median above -5%. Only the champion (or `LIVE_ARM`) may trade in LIVE.

## 8. Memory

The bot records entry conditions (arm, liquidity, age, momentum) and the outcome.

- a losing streak in similar conditions produces a `WARN` and a block,
- after a loss, similar entries wait 30 minutes,
- a loss ≤ `MEMORY_SHOCK_PCT` (-50%) blocks immediately,
- a winning streak produces a `PATTERN`, which enlarges the position.

## 9. Adaptive mode (paper only)

With `PAPER_ADAPTIVE_MODE=true` (default) the profile from `ml/ml_base/adaptive_strategy.py` picks
the active arms and splits capital between them. It can also pause all entries (`WAIT`).
With `false` all four play, which you need if you want to compare them.

## 10. Background threads

| What | How often |
|---|---|
| tick (data, entries, exits) | `TICK_SEC` 30 s |
| LIVE positions | `LIVE_TICK_SEC` 5 s |
| copy trading | `COPY_TICK_SEC` 60 s, separate thread |
| rejected-token observer | `OBSERVER_TICK_SEC` 60 s, separate thread |
| retention | once a day |

## 11. Copy trading and ML

**Copy trading** follows KOL / smart-money wallets and records paper positions. Auto-copy is enabled
by `COPY_AUTO_COPY=YES`; real copying is blocked.

**ML** collects features and outcomes, trains candidate models and evaluates them. It does not decide trades.
A message about a failed candidate training usually means the model did not pass the quality threshold.
Details: [ML package](../../ml/README.md), [analytics](../ANALYTICS.md).
