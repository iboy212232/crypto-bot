"""Append-only, best-effort telemetry for LIVE swap execution quality."""

# Table of contents (main elements):
# - record


import json
import logging
import os
import time

log = logging.getLogger("execution_quality")
DEFAULT_FILE = os.getenv("DEX_EXECUTION_FILE", "dex_execution.jsonl")


def record(event: dict, path=None) -> bool:
    """Append one JSON event; telemetry failures must not affect trading."""
    if not isinstance(event, dict):
        raise ValueError("execution event must be an object")
    payload = {"recorded_at": time.time(), **event}
    try:
        line = json.dumps(payload, allow_nan=False, sort_keys=True)
        with open(path or DEFAULT_FILE, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return True
    except (OSError, TypeError, ValueError) as exc:
        log.warning("execution telemetry not recorded: %s", exc)
        return False
