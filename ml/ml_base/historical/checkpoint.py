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


def _safe_path(path, data_dir=None):
    try:
        p = Path(path).resolve()
    except Exception:
        return False
    if data_dir is not None:
        try:
            root = Path(data_dir).resolve()
            if root not in p.parents and p != root:
                return False
        except Exception:
            return False
    if ".." in str(path):
        return False
    return True

def is_completed(state, key, path=None, checksum=None, size=None, data_dir=None):
    info = state.get("partitions", {}).get(key)
    if not info or info.get("status") != "completed":
        return False
    if path is not None:
        if not _safe_path(path, data_dir):
            return False
        pp = Path(path)
        if not pp.exists():
            return False
        if info.get("size") is not None:
            try:
                if pp.stat().st_size != int(info.get("size")):
                    return False
            except Exception:
                return False
    if checksum is not None:
        if info.get("checksum") not in (None, checksum) and info.get("checksum") != checksum:
            return False
    if path is not None and info.get("checksum") is not None:
        try:
            from .checksum import sha256_file
            if sha256_file(path) != info.get("checksum"):
                return False
        except Exception:
            return False
    return True
