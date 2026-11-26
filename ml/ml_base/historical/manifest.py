"""Import manifest (provenance) with atomic write."""

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from .checksum import sha256_file


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def create_manifest(data, target_path):
    """Write manifest atomically (tmp + rename). Returns manifest dict."""
    mid = data.get("manifest_id") or str(uuid.uuid4())
    manifest = dict(data)
    manifest["manifest_id"] = mid
    manifest.setdefault("created_at", _utc_now())
    target_path = Path(target_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = target_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, default=str, indent=2), encoding="utf-8")
    os.replace(tmp, target_path)
    return manifest


def load_manifest(path):
    p = Path(path)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def add_file_entry(manifest, path, checksum=None, size=None):
    manifest.setdefault("files", [])
    p = Path(path)
    entry = {"path": str(p), "size": size if size is not None else (p.stat().st_size if p.exists() else None),
             "checksum": checksum if checksum is not None else (sha256_file(p) if p.exists() else None)}
    manifest["files"].append(entry)
    return manifest
