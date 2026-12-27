"""Lock on NEW LIVE entries (stage L0).

Applies until stage L3 is completed and approved. It deliberately cannot be
lifted by an environment variable or by .env: a change requires editing this file
and the code review.

The lock concerns buying only. Managing existing LIVE positions
(quoting, reconciliation, sell attempts, loss limits) works as before.
"""

import os
from pathlib import Path

LIVE_ENTRIES_APPROVED = False

BLOCK_REASON = ("new LIVE entries are locked until stage L3 is completed and approved "
                "(live_gate.py)")


def stop_file():
    return Path(os.getenv("DEX_STATE_FILE", "dex_state.json")).with_name("live_buys.stop")


def emergency_stopped():
    try:
        stop_file().stat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def live_entries_allowed() -> bool:
    return LIVE_ENTRIES_APPROVED is True and not emergency_stopped()
