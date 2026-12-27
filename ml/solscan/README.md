# Solscan • history and local training

Run from the cryptobot-main directory, in a Python 3.12 environment with the project dependencies. The module does not require the bot to run or access to its databases. It places no orders.

```bash
python -m pip install -r requirements.txt -r ml/requirements-ml.txt
python -m ml.solscan --help
```

Ustaw SOLSCAN_API_KEY in the environment or a local .env file. Do not paste the key into program parameters. Access to the relevant Solscan Pro API methods is required. Depending on the plan, requests may incur costs.

## Running

The first example fetches up to 20 pages of the history of the chosen token in one cycle. Put in the public mint address. With a large number of transactions repeat the command to fetch further pages.

```bash
python -m ml.solscan --token MINT_ADDRESS --hours 6 --dir ml/data/single
python -m ml.solscan --auto --limit 3 --interval 900 --budget 20 --dir ml/data/trendy
python -m ml.solscan --wallets ../axiom-wallets.txt --interval 900 --budget 20 --dir ml/data/axiom
python -m ml.solscan --offline --dir ml/data/axiom
```

- **token** fetches [token swaps](https://pro-api.solscan.io/pro-api-docs/v2.0/refe/v2-token-defi-activities).
- **auto** picks tokens from [the hourly ranking](https://pro-api.solscan.io/pro-api-docs/v2.0/refe/v2-token-trending). Historical results of this group are biased by the selection of tokens that are popular at fetch time.
- **wallets** reads a TXT with addresses or an Axiom JSON with a trackedWalletAddress field. Up to half of the request limit goes to [wallet history](https://pro-api.solscan.io/pro-api-docs/v2.0/refe/v2-account-defi-activities). Picks the recently bought tokens and fetches their market history. With 556 addresses and a limit of 20 the first pass is at least 56 cycles. The list is read at the start of every cycle.
- **offline** recomputes the report and the model without API access.

Without interval the program ends after one cycle. With interval it waits the given number of seconds after each cycle. Ctrl+C stops the process. The budget limit applies to requests per cycle, not to the cost of the whole session. For an interval of 900 s and a limit of 20 that is up to 1920 requests per day. Missing permissions abort the program. On a 429, a server error or network problems the loop retries in the next cycle.

## Data and results

One directory means one experiment and one writing process. Use a new directory for another period or an independent model. The hours parameter sets the initial window for a new address. Previously added tokens stay in rotation, the limit sets the number of candidates picked per cycle. Over time the database size and the recomputation cost grow. Check the time progress in minutes.csv, especially for very active tokens.

- history.sqlite3 holds the swap history (trades), buys pointing to tokens (discoveries), data ranges (coverage) and progress (jobs). The unfinished field covers tasks with an unfinished window. Fetching goes from the oldest page, 100 records at a time. Finishing a page and writing the data happen in one SQLite transaction.
- minutes.csv shows the UTC minute end time, the median of trade prices, the number of swaps, unique addresses and volumes in the quote currency. External swap routes against SOL/WSOL, USDC or USDT are processed. Other pairs are skipped. Identical swaps in one transaction may be counted as one.
- report.json holds the training state, the model parameters and the latest estimates with the observation time. These are not current rates. The shared market model is retrained after each cycle. It needs at least 100 examples, 60 for training, 20 for testing and both classes in training. It uses five consecutive minutes and predicts whether the median price five minutes later will be higher. Missing minutes break a sample. About 20% of the newest examples are used for evaluation, with a gap that protects against future results leaking into training.
- Compare the brier with the baseline_brier. The lower the better. The reference point is the constant rate of rises in the training set. The result ignores slippage, fees and the feasibility of execution. The model does not affect PAPER or LIVE.
