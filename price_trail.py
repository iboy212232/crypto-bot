"""The price trail of a closed paper position: the trade chart without GeckoTerminal.

The bot appends one JSON line per closed position (key: position_id); panel
reads it when GeckoTerminal returns 429 or has no candles.
"""
import json
import os


def trails_file(state_file):
    return os.getenv("DEX_TRAILS_FILE") or os.path.join(
        os.path.dirname(os.path.abspath(state_file)), "dex_trails.jsonl")


def save_trail(path, position_id, trail):
    if not position_id or not trail:
        return
    line = json.dumps({"position_id": position_id, "trail": trail}) + "\n"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def load_trail(path, position_id):
    # shortcut: the file is read whole on every chart open and never
    # trimmed; with tens of thousands of trades add an index or retention.
    if not position_id:
        return []
    found = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("position_id") == position_id:
                    found = row.get("trail") or []
    except FileNotFoundError:
        pass
    return found
