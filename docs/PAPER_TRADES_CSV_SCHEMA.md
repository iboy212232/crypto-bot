# `dex_trades.csv` — fixed paper schema and migration (Stage 1)

## Contract

The only paper writer is `dex_bot.Engine._write_trade()`, which calls
`paper_trades.append_paper_trade()`. The schema is defined in one place —
`paper_trades.PAPER_TRADE_FIELDS` — in the order from where the record is created
(`dex_bot.Engine._close_position`):

```
trade_id, ts, arm, name, mint, pool, entry_ts, entry_price, exit_price,
qty, usd, pnl_usd, pnl_pct, reason, hold_min
```

**Audit note:** the input document mentions 16 fields. Verifying the code
(`dex_bot.py`, `dict(trade_id=..., hold_min=...)`) unambiguously gives **15 fields**.
No invented field was added; the GUI creates extra keys (`time`,
`exit_ts`) in memory only, not in the CSV file.

Write rules:

- a new file always gets the canonical header;
- appending always uses the canonical field list, regardless of the order of keys
  in the dictionary passed in;
- a missing required key, an unknown key or `None` in a mandatory field
  ends in `PaperTradeSchemaError` — a faulty record reaches neither the disk
  nor the engine memory;
- `pool`, `entry_ts`, `entry_price`, `qty` may be `None` and are written
  as an empty field (as `csv.DictWriter` did so far);
- if an existing file has a different header, the write **refuses** to append
  and suggests a migration. There is no automatic migration at bot startup.

The readers (`Engine._load`, `gui.app.read_csv`, `/api/trades`, `/api/trade-chart`)
stay tolerant of the old header; after the migration they read the same values without
a column shift.

## Migrator

`paper_trades.py` is runnable and changes nothing by default:

```bash
# Preview — no write, no backup:
python paper_trades.py --file dex_trades.csv --dry-run

# Only after checking the report and with separate consent:
python paper_trades.py --file dex_trades.csv --apply
```

Supported headers:

- the target 15-field one — the migrator reports `already-current`, makes no backup
  and does not change the file (idempotence);
- the historical 8-field one:
  `ts,arm,name,mint,pnl_usd,pnl_pct,reason,hold_min`.

A mixed file (an 8-field header under which an older bot version appended full
15-field records) is also supported: 15-field rows are mapped to the target
schema as long as the numeric and required fields match that order; otherwise
the migration is aborted. File permissions are preserved.

The compatibility rule is explicit: the eight old fields are copied under the same
names, and the remaining seven (`trade_id`, `pool`, `entry_ts`,
`entry_price`, `exit_price`, `qty`, `usd`) get an empty value. No synthetic
identifiers, prices, pools or volumes are created.

Safety:

- `--apply` creates a unique backup `<file>.bak.<timestamp>` (without overwriting
  existing backups), writes to a temporary file in the same directory,
  performs `flush` + `fsync`, and then `os.replace`;
- a row error (wrong number of columns), an unsupported header or a write
  error aborts the migration without replacing the original;
- the report gives `rows in / migrated / unchanged / skipped / errors`; empty
  rows are skipped and counted as `skipped`.

Live trading (`dex_live_trades.csv`, `Engine._write_live`) has its own format
and its own writer; no part of this contract applies to it.

## Reading the history (`load_paper_trades`)

The bot (`Engine._load`) and the dashboard (`gui.app.read_paper_rows`) read the file through
`paper_trades.load_paper_trades()`:

- the row format follows from the number of columns (8 = historical, 15 = canonical), so a
  mixed file reads correctly regardless of the header;
- every row is validated separately (required: `ts > 0`, `pnl_usd`, `pnl_pct`,
  `arm`, `reason`; optional numbers must be numbers if filled in);
- a bad row is skipped and reported with its line number (in the bot logs and in the
  dashboard `invalid_rows` field); the valid rows around it are kept;
- the id of old records without `trade_id` is the number of the non-empty file row, so it
  does not shift because of errors.

`/api/trades` returns records newest first (`exit_time` descending), and only then
paginates. For equal times the file order is kept.

## Writing to an incompatible file

If the file has the historical header, `_write_trade` does not append a record in the canonical
schema. The record goes to `dex_trades.csv.unwritten.jsonl` (with a description of the error),
and an error appears in the logs. The trade is not lost, and the main file is not
changed. Fixing this requires a migration (`paper_trades.py --apply`), after
which the `.unwritten.jsonl` files have to be moved by hand.
