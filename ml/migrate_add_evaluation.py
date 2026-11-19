"""Additive migration: ensure model_evaluations table exists (Stage 6)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.ml_base.store import connect, DEFAULT_DB


def migrate(db_path=DEFAULT_DB):
    con = connect(db_path)
    con.close()
    return True


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(DEFAULT_DB))
    args = parser.parse_args()
    migrate(args.db)
    print("migration complete")
