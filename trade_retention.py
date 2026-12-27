"""Retention of closed trades in CSV files (paper and LIVE).

Setting ``TRADE_RETENTION_DAYS`` (days, number >= 0; 0 = do not delete anything).
The bot once a day deletes rows older than N days from ``DEX_TRADES_FILE`` i
``DEX_LIVE_TRADES_FILE``, counting by the column ``ts`` (close time).

Safety rules:
- a row with an unreadable ``ts`` is NOT deleted (we do not know how old it is);
- rows keep the original format (also mixed old/new) and the header;
- a backup is made before every deletion ``<file>.bak.<marker>``;
- the write is atomic (a temporary file + ``os.replace``).

Not covered: the SQLite ledger (immutable by design, audit), the LIVE decision log
(``dex_live_decisions.jsonl``, audit trail) nor ``wallet_snapshots`` (own
tool: ``tools/wallet_retention.py``).

Manually (preview by default)::

    python tools/trade_retention.py --file dex_trades.csv --days 30
    python tools/trade_retention.py --file dex_trades.csv --days 30 --apply
"""

from __future__ import annotations

import csv
import os
import stat
import tempfile
from datetime import datetime, timezone

from paper_trades import LEGACY_PAPER_TRADE_FIELDS, PAPER_TRADE_FIELDS, _make_backup

SECONDS_PER_DAY = 86400.0


def parse_retention_days(raw) -> float:
    """Validates a value from env. Empty = 0 (disabled). A negative or non-number = error."""
    text = ("" if raw is None else str(raw)).strip()
    if not text:
        return 0.0
    try:
        days = float(text)
    except ValueError:
        raise ValueError(f"TRADE_RETENTION_DAYS={raw!r}: a number of days was expected (e.g. 30)")
    if days != days or days < 0:  # NaN or negative
        raise ValueError(f"TRADE_RETENTION_DAYS={raw!r}: must be >= 0")
    return days


def _ts_index(header, raw):
    """Column index ``ts`` for a given row; None when it cannot be determined."""
    if "ts" in header and len(raw) == len(header):
        return header.index("ts")
    # The old paper format (8 columns) starts with ``ts``, the canonical one has ``trade_id`` at the start.
    if tuple(header) == PAPER_TRADE_FIELDS and len(raw) == len(LEGACY_PAPER_TRADE_FIELDS):
        return LEGACY_PAPER_TRADE_FIELDS.index("ts")
    return None


def _ts_value(raw, index):
    if index is None or index >= len(raw):
        return None
    try:
        return float(raw[index])
    except (TypeError, ValueError):
        return None


def prune_csv_by_ts(path, days, now=None, apply=False):
    """Deletes rows from ``ts`` older than ``days`` days. Returns a report (dict).

    ``days`` <= 0 does nothing. A missing file = an empty report. Without ``apply`` it only counts.
    """
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    report = dict(path=os.fspath(path), days=days, applied=False, rows_in=0,
                  removed=0, kept=0, kept_unknown_ts=0, backup=None,
                  cutoff_utc=None, error=None)
    if days <= 0 or not os.path.isfile(path):
        return report
    cutoff = now - days * SECONDS_PER_DAY
    report["cutoff_utc"] = datetime.fromtimestamp(cutoff, timezone.utc).isoformat()
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        report["error"] = f"cannot read: {exc}"
        return report
    if not rows:
        return report
    header = [cell.strip() for cell in rows[0]]
    kept_rows = []
    for raw in rows[1:]:
        if not raw or not any(cell.strip() for cell in raw):
            continue
        report["rows_in"] += 1
        ts = _ts_value(raw, _ts_index(header, raw))
        if ts is None:
            report["kept_unknown_ts"] += 1
            kept_rows.append(raw)
        elif ts >= cutoff:
            kept_rows.append(raw)
        else:
            report["removed"] += 1
    report["kept"] = len(kept_rows)
    if not apply or report["removed"] == 0:
        return report
    report["backup"] = _make_backup(path)
    _atomic_rewrite(path, rows[0], kept_rows)
    report["applied"] = True
    return report


def _atomic_rewrite(path, header_row, rows):
    target = os.fspath(path)
    directory = os.path.dirname(os.path.abspath(target))
    fd, tmp = tempfile.mkstemp(prefix=".retention.", suffix=".tmp", dir=directory)
    try:
        os.chmod(tmp, stat.S_IMODE(os.stat(target).st_mode))
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(header_row)
            writer.writerows(rows)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        tmp = None
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def prune_configured(paths, days, log=None):
    """Called by the bot: cleans every file and returns a list of reports."""
    reports = []
    for path in paths:
        report = prune_csv_by_ts(path, days, apply=True)
        reports.append(report)
        if log is not None and (report["removed"] or report["error"]):
            log(report)
    return reports
