"""Checkpoint persistence for resumable imports."""

import json
import os
from pathlib import Path
from typing import Any, Dict


def _path(data_dir, name="checkpoint.json"):
    d = Path(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d / name


def load_checkpoint(data_dir):
    p = _path(data_dir)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_checkpoint(data_dir, state: Dict[str, Any]):
    p = _path(data_dir)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, default=str, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def mark_partition(state, key, status, **meta):
    state.setdefault("partitions", {})
    state["partitions"][key] = {"status": status, **meta}
    return state


def is_completed(state, key, path=None, checksum=None):
    info = state.get("partitions", {}).get(key)
    if not info or info.get("status") != "completed":
        return False
    if path is not None and not Path(path).exists():
        return False
    if checksum is not None and info.get("checksum") != checksum:
        return False
    return True
