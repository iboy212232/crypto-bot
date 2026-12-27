# Wallets in the Strategy Lab

The module runs in the PAPER process in `quote` mode. It places no orders and does not enable copy trading. Besides the reports fetched by the bot, the Lab runs [limited ownership sampling](ML_TOURNAMENT.md#wallets).

## Time and sources

- `pump_launches` supplies the creator address and the launch detection time. The model sees the number of their earlier launches, the number in the previous day and the gap since the last launch. Data from `token_intel` can recognise the creator only after the report is saved. Current addresses do not enter the feature vector.
- `copy_signals` supplies balance changes from the last 300 seconds. A quality of OK and two times earlier than the decision are required, i.e. the observation time and the signal time. A large change means at least 1000 USD after converting the token amount at the decision price. Creator changes are counted separately. A transfer may change a balance without a buy or sell.
- `lab_ownership` keeps ownership aggregates from the report known at the moment of the PAPER decision. Changes in percentage points concern owners visible in both reports, at most two hours apart. For a large owner we require 1% in the previous report. The report cache lasts an hour. After a restart the first observation starts a new pair of measurements. The holder list may include technical accounts.
- Missing data is not confirmation of no activity. A swap archive without a fetch time is excluded from the test. Balance data may be stale. The dashboard shows the last observation in the whole database and the coverage separately for each window.

## Evaluation

The models for 15–70 seconds, paths up to 5 minutes and 22–35 minutes count one example per token in each window. The historical comparison trains two versions on the same chronological split. The baseline version skips all features with the `w_` prefix. We use only results known before the start of the test part. Results on new data are separate from the historical test.

New forecasts are saved in `meme_wallet_predictions` in `strategy-lab.sqlite3`. The previous ones stay in `meme_predictions`. The dashboard uses the `/api/strategy-lab` report. The statistics concern only cases with an available price. Low coverage and a small sample limit the comparability of results.

## PAPER thresholds and the initial buy

In strategy-lab.sqlite3 the paper_epochs table keeps the start of path_v2 across restarts.
In meme-ml.json the groups.path.variants field compares simulations on the saved
forecasts after that date, for complete price paths only.
All of them use a stop threshold below 25%, block 300 seconds separately and use
10 USD. Changing the threshold concerns the probability of +50% before the stop.
Results are recomputed after the dataset is refreshed. A lack of liquidity in the measurements may
exclude a path from the evaluation. This limits the reliability of the simulation.

The dev_launch table in lab-wallets.sqlite3 stores initialBuy and the available solAmount
from create messages. The features require an earlier record and a known creator.
The buy at launch and later flows are measured separately.

## Dev Wallet Tracker

The tracker uses only the public Solana node. The daily UTC budget
in dev-tracker.sqlite3 survives a restart. The 128 MB limit covers received WebSocket
and HTTP content without protocol overhead. After it is exceeded there is a pause
after the last message. At most 32 subscriptions, 96 connection attempts, 12,000 control
messages and 300 HTTP attempts a day. Disabling the paid failover concerns the tracker.
HTTP checks selected outflows outside Pump.fun. The stream does not replay gaps.
Confirmed TradeEvent events of the Pump.fun program are recorded, for tokens
with 6 decimal places. A balance outflow does not trigger a PAPER sale.
Observation lasts up to 30 minutes from launch, with rotation and priority for new forecasts.
The record concerns the creator wallet from pump_launches and a positive buy in dev_launch.

The groups.path.variants report keeps the original thresholds. The dev report compares
the same entries since dev_v1 in paper_epochs based on the saved forecasts
and complete paths. All variants reserve the full 300 s, even with an
earlier exit. With no signal or data the baseline result applies.
Dev Guard reacts to the first sale seen after the entry. Dev Guard 25
sums the sales after the entry relative to the initial buy. The exit happens
after the next quote. Earlier moves and a lack of full coverage may understate the sum.

Dev ML uses logistic regression on earlier closed windows.
Once per token, at the first read with a sale or 60 s after the entry,
it predicts a price drop of at least 15% or a halving of liquidity
in the rest of the window. The exit threshold is 60%. It needs 40 examples, five
with a sale and at least five for each class. The result is computed after the window
closes, only from information available at the simulated moment of the decision.
The dataset also includes rejected tokens. The result is a simulation, and coverage
means even a partial overlap with the subscription window.

An audit of all available path forecasts runs in /app with the command `python -B -m tools.audit_meme_forward`. It also covers data from before the variants were launched and an additional 55% threshold.
