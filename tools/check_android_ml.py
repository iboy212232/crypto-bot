"""Run ledger crash tests on Linux and the full ML suite on the host."""

import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    linux = ["wsl.exe", "-d", "Ubuntu", "--", "python3"] if os.name == "nt" else [sys.executable]
    ledger = subprocess.run(
        [*linux, "-B", "-m", "unittest", "-v", "tests.test_ledger_durability"], cwd=ROOT
    )
    # Missing optional packages must fail this dedicated run even if pytest would skip tests.
    dependencies = subprocess.run(
        [sys.executable, "-c", "import numpy, pandas, scipy, sklearn, joblib, pytest"], cwd=ROOT
    )
    if dependencies.returncode:
        print("Install pytest and ml/requirements-ml.txt in the test environment.", file=sys.stderr)
        return 1
    ml = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "ml/tests"], cwd=ROOT)
    return ledger.returncode or ml.returncode


if __name__ == "__main__":
    raise SystemExit(main())
