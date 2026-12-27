# PAPER tournament

The Lab tab of the dashboard shows two separate comparisons. “Since deployment” contains forecasts saved after the tournament began and before the position was closed. “History” simulates the last part of the period that has price samples. The rules were made after looking at the results of older trades, so the historical replay serves to check how things work. Judging effectiveness requires later observations.

## Common test rules

Each of the five variants puts 10 USD on every opportunity that meets its rule, with no limit on capital or on the number of positions. With a 100 USD limit the models quickly lost funds and stopped playing, so the results could not be compared. All of them use the same PAPER entries and reference prices. The order is decided by the mean result per entry. The 95% range accounts for repeats of a token and appears from 30 different tokens. Without it the model stays out of the ranking. The fee per side is 0.5%, slippage is 1% plus twice the position value divided by liquidity. A liquidity collapse halves the payout. Results are expressed in USD. Drawdown is counted after realisation. The result covers settled opportunities only.

| Variant | Rule |
|---|---|
| A Bot | All entries, the bot baseline exit with common costs |
| B Defender | A chance of a positive result of at least 10% |
| C Sniper | At least a 25% chance of a 50% rise before the stop within 5 minutes |
| D Exit | An earlier target of 20% or 45%, a stop of 6% or 10%, a trailing stop from 15%, executed on the next read or at the bot exit |
| E Hybrid | B and C, a positive forecast net value, a 30% loss risk below 25%, no unusual-buys flag, exit D |

Detection of fast growth uses separate price path labels from the Lab. The first 15 seconds and incomplete paths are not proof of a hit. The exit model may shorten positions only when price reads are available. Without an earlier execution the baseline exit applies.

## Training

Data from the last seven days is weighted by age and by the number of repeats of a token. The weights halve every two days. A strategy gets its own model from 100 samples, 30 different tokens and 10 wins. The others use a shared one. The outputs are the chance of profit, the risk of a loss of at least 30%, and the mean positive and negative components of the result. For training we clip results to the range from −100% to +100%. Settlement keeps the full simulation result.

Market signals come from earlier PAPER closes in the last hour, at least five. Unusual activity requires at least five buys per buyer and turnover greater than or equal to twice the liquidity, or a share of buys from 90%. The indicator does not settle the question of manipulation.

## Forecasts from RugCheck and GMGN

The “ML · PAPER trade result” table compares three models on the same entries: baseline, test and test with RugCheck and GMGN features. RugCheck gives a risk score, locked LP, mint and freeze authorities, launchpad, the number of the creator earlier launches and risk names. GMGN gives the number of smart money and KOL, the rug ratio and the bundler rate. The values come from the record at entry, and missing data stays unknown. The dashboard shows how many closed trades have this data. The new features do not go into the tournament or into bot decisions.

## Wallets

In discovery mode raw Helius events additionally give balance changes in a separate Lab database. The signature, mint and owner key prevents repeats. The function does not start copy trading. If the webhook is silent, the state in the dashboard shows no changes. Independently, limited sampling of public RugCheck reports runs, at most one query every 30 seconds with a pause after errors. We compare the observed shares of the same holders, excluding recognised liquidity accounts. The report may come from the cache. A change in share does not prove a sale.

The data goes to lab-wallets.sqlite3 and is attached only for reads from before the entry, not older than five minutes. The addresses serve to link events and are not published in the report. Values from before the deployment without an assigned availability time stay excluded. The tournament saves forecasts in the forecasts_v1 table in strategy-lab.sqlite3.

## Trades

The “Trades” tab breaks down all closed PAPER trades from `trades.sqlite3` by exit reason, holding time, first price after entry, liquidity and the position share of liquidity. It shows the period since the test start and the earlier one separately. The `lab_trades.py` report is computed every 5 minutes, only reads data and does not change bot decisions. The filters “Liquidity ≥ 20k USD” and “Position < 1% of liquidity” were chosen after looking at the results up to 23.12.2026, so evaluating them requires later entries.
