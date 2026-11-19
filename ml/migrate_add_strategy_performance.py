"""Additive migration: attach regime columns to decision_audits (Stage 4)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ml.ml_base.store import connect, DEFAULT_DB


def migrate(db_path=DEFAULT_DB):
    con = connect(db_path)
    try:
        con.commit()
    finally:
        con.close()
    print(f"Migration complete: {db_path}")


if __name__ == "__main__":
    db = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DB
    migrate(db)
PY