# Candle history for wallets

A process in the container `cryptobot-gecko` reads a finished dump
`/input/history.sqlite3` without writing. The input file must remain unchanged
while running. The queue and results are in `/data/gecko.sqlite3`.
On the server this is `/mnt/storage/cryptobot-gecko/data/gecko.sqlite3`.

## Source choice

Each window covers at least an hour before the observed swap and three
hours after it. Adjacent windows of the same token may be merged up to 1000 minutes.
The first windows of tokens present in many wallets take priority.

First the fetcher asks GMGN for one-minute candles in USD by the token address.
Value `gmgn` in the column `pool` means the token series, without pointing to a specific
pool. API request times are in milliseconds, in SQLite in UTC seconds.
The gap between requests is at least 3 seconds. When there is no data,
GMGN is disabled or blocked for longer, the fallback path works.

1. For a new token DexScreener supplies Solana pool addresses. They stay
   in the table `dex_pools`. Existing lists from Gecko are still used.
2. The fetcher skips pools created after the window. It prefers pools already present
   during the first swap. Current liquidity helps decide the order
   pool checks. It is not a historical training feature.
3. GeckoTerminal supplies one-minute OHLCV in USD. If the two best
   the DexScreener proposals give no data or there is no suitable pool,
   the fetcher also checks the Gecko list and at most two other pools.
   Empty responses and 404s are recorded separately for the window and the pool in `misses`.
4. State `data` means at least one valid candle from the chosen source.
   Gaps and migrations between pools are possible. Before training one has to confirm
   coverage of the entry and exit minutes. Gaps must not be replaced with a zero price.

## Limits and diagnostics

The Gecko gap starts at 40 seconds. After a 429 it grows by 50% up to 180 seconds.
There is also a separate pause from 90 seconds to an hour on consecutive errors,
extended according to Retry-After. Successful responses shorten the gap gradually
up to 30 seconds. DexScreener has its own limit. The limit state is in SQLite.
Counters in `requests` cover the period since the hybrid was deployed.

```sql
SELECT kind, status, n FROM requests ORDER BY kind, status;
SELECT provider, datetime(ready,'unixepoch') AS next_utc, delay, failures FROM limits;
SELECT state, count(*), sum(bars) FROM jobs GROUP BY state;
SELECT count(*) AS unique_candles FROM candles;
```

For checking use `docker logs --tail 20 cryptobot-gecko`.
When finished the process sleeps. The queue is served by one process per database.

## Fetcher configuration

The history container cannot see the bot secrets. It uses the public demo by default.
Provide your own key in the container environment as `GMGN_API_KEY`, e.g. through
separate `--env-file` with permissions 600. The variable `GMGN_ENABLED=false`
leaves only the DexScreener and Gecko path. Do not pass the whole bot file.
When run in the repository with the command `python -m ml.gecko_history`
the module also reads the project configuration through envfile.

The container runs the Python archive under the existing path `/job.py`.
To restore the archive from the project directory, run the command below.

```bash
python3 - <<'PYTHON'
import zipfile
with zipfile.ZipFile("ml/data/gmgn_worker.pyz", "w") as archive:
    archive.write("gmgn.py")
    archive.write("ml/gecko_history.py", "__main__.py")
PYTHON
```

WebUI → Micro AI → Candle fetching saves the choice in /data/candle-source
through the cryptobot-candles service. Default auto (GMGN, then Dex + Gecko).
The gmgn mode waits for the GMGN limit without switching, hybrid looks for pools through
DexScreener and GeckoTerminal, gecko uses GeckoTerminal only.
A change from the next window, without re-fetching finished tasks.
In the fetcher archive /job.py the __main__.py file corresponds to ml/gecko_history.py.
