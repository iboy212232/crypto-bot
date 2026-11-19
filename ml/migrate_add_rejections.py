"""Additive migration: add rejections table to ml_events.sqlite3.

This migration adds a `rejections` table for Stage 1: Rejection Analytics.
It does NOT modify any existing tables' data — it only adds the new table.
"""

import sqlite3
from pathlib import Path


def migrate(mdb_path: Path | None = None) -> dict:
    """Run the additive migration. Returns a summary dict."""
    path = mdb_path or Path(__file__).resolve().parent / "data" / "ml_events.sqlite3"
    con = sqlite3.connect(str(path))
    cur = con.cursor()
    summary: dict = {"tables_before": [], "tables_after": [], "rejections_created": False, "errors": []}

    try:
        # Record tables before
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        summary["tables_before"] = [r[0] for r in cur.fetchall()]

        # Create the rejections table (additive — no data loss)
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS rejections (
                rejection_id TEXT PRIMARY KEY,
                mint TEXT,
                pool TEXT,
                detected_at REAL NOT NULL,
                source TEXT,
                stage TEXT,
                reason_code TEXT NOT NULL,
                reason_text TEXT,
                provider TEXT,
                metadata_json TEXT,
                schema_version INTEGER NOT NULL DEFAULT 1,
                dedup_key TEXT,
                created_at REAL NOT NULL DEFAULT (unixepoch())
            )
            """
        )
        summary["rejections_created"] = True

        # Add schema_version to decisions if missing (SQLite >= 3.31.0 supports IF NOT EXISTS for ALTER, but we use try/except)
        try:
            cur.execute("ALTER TABLE decisions ADD COLUMN schema_version INTEGER NOT NULL DEFAULT 1")
        except sqlite3.OperationalError as e:
            summary["errors"].append(f"decisions.schema_version: {e}")

        con.commit()

        # Record tables after
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        summary["tables_after"] = [r[0] for r in cur.fetchall()]

    except Exception as exc:
        summary["errors"].append(str(exc))
    finally:
        con.close()

    return summary


if __name__ == "__main__":
    result = migrate()
    print("Migration result:")
    print(f"  Tables before: {result['tables_before']}")
    print(f"  Tables after:  {result['tables_after']}")
    print(f"  Rejections table created: {result['rejections_created']}")
    if result["errors"]:
        print(f"  Errors: {result['errors']}")
    else:
        print("  No errors.")