# Stage 7 — integration tests, hardening and final documentation

Status: DONE

## Scope

- Added runtime integration tests in `tests/test_stage7_integration.py`.
- Added ML integration tests in `ml/tests/test_stage7_integration.py`.
- Hardened rejection analytics integration in `dex_bot.py` (best-effort, fail-safe).
- Updated `ml/INTEGRATION_NOTES.md` with Stage 1-6 boundaries.

## Tests

Commands:

- `./venv/bin/python -m unittest discover -s tests -v`
- `./venv/bin/python -m unittest discover -s ml/tests -v`
- `./venv/bin/python -m py_compile dex_bot.py gmgn.py ml/ml_base/*.py`
- `git diff --check`

Results:

- Runtime: 17 tests, OK.
- ML: 58 tests, OK.
- py_compile: OK.
- git diff --check: OK.

## Safety

- `LIVE_MODE` remains `off`.
- No real transactions, signing, transfers, or wallet access.
- Risk Engine thresholds unchanged.
- Analytics failures are logged and do not affect trading decisions.
- Migrations are additive and idempotent.

## Rollback

Revert the Stage 7 commit; remove `tests/test_stage7_integration.py`,
`ml/tests/test_stage7_integration.py`, and `docs/STAGE_7_REPORT.md` if needed.
The rejection-analytics integration in `dex_bot.py` can be removed independently
without affecting trading behavior.