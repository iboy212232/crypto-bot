"""Import manager: orchestrates plan + fetch with checkpoint, retry, manifest."""

import os
from datetime import datetime, timezone
from pathlib import Path

from .contracts import ImportRequest, ImportResult, IMPORT_STATUSES
from .checkpoint import load_checkpoint, save_checkpoint, mark_partition, is_completed
from .manifest import create_manifest, add_file_entry
from .checksum import sha256_file


def _data_dir(request):
    if request.target_dir:
        return request.target_dir
    base = os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data")
    return base


def run_import(adapter, request, http_get=None, sleep_fn=None):
    """Run a bounded import. Returns ImportResult. No mass download."""
    started = datetime.now(timezone.utc).isoformat()
    errors = []
    records_seen = 0
    records_written = 0
    partitions_seen = 0
    bytes_downloaded = 0
    checksum = None

    ok, errs = request.validate()
    if not ok:
        return ImportResult(status="SOURCE_ERROR", source_id=request.source_id,
                            dataset_type=request.dataset_type,
                            requested_range=f"{request.start}..{request.end}",
                            errors=errs, started_at=started,
                            finished_at=datetime.now(timezone.utc).isoformat())

    if request.dry_run or not request.allow_network:
        # plan only
        plan = adapter.plan(request)
        return ImportResult(status="DRY_RUN", source_id=request.source_id,
                            dataset_type=request.dataset_type,
                            requested_range=f"{request.start}..{request.end}",
                            partitions_seen=len(plan.get("partitions", [])),
                            started_at=started,
                            finished_at=datetime.now(timezone.utc).isoformat(),
                            coverage_notes="dry run / network disabled")

    data_dir = _data_dir(request)
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    ckpt = load_checkpoint(data_dir)

    plan = adapter.plan(request)
    partitions = plan.get("partitions", [])[:request.max_partitions]

    for part in partitions:
        key = str(part) if not isinstance(part, dict) else (part.get("id") or part.get("name") or str(part))
        if is_completed(ckpt, key):
            continue
        partitions_seen += 1
        if partitions_seen > request.max_partitions:
            break
        mark_partition(ckpt, key, "running")
        save_checkpoint(data_dir, ckpt)
        try:
            raw, status = adapter.fetch_partition(part, request)
            if status != "OK":
                if status == "RATE_LIMITED":
                    mark_partition(ckpt, key, "failed", error=status)
                    save_checkpoint(data_dir, ckpt)
                    errors.append(status)
                    # stop on rate limit
                    break
                mark_partition(ckpt, key, "failed", error=status)
                save_checkpoint(data_dir, ckpt)
                errors.append(status)
                continue
            parsed = adapter.parse_partition(raw, part)
            n = len(parsed) if isinstance(parsed, list) else 0
            records_seen += n
            # write raw file
            part_dir = Path(data_dir) / "raw" / request.source_id / request.dataset_type
            part_dir.mkdir(parents=True, exist_ok=True)
            fname = (part.get("name") if isinstance(part, dict) else str(part)) or "partition"
            fpath = part_dir / (str(fname).replace("/", "_") + ".bin")
            fpath.write_bytes(raw if isinstance(raw, (bytes, bytearray)) else str(raw).encode())
            csum = sha256_file(fpath)
            checksum = csum
            records_written += n
            mark_partition(ckpt, key, "completed", checksum=csum, path=str(fpath))
            save_checkpoint(data_dir, ckpt)
            bytes_downloaded += len(raw) if isinstance(raw, (bytes, bytearray)) else len(str(raw).encode())
        except Exception as e:
            mark_partition(ckpt, key, "failed", error=str(e))
            save_checkpoint(data_dir, ckpt)
            errors.append(str(e))

    # manifest
    manifest_dir = Path(data_dir) / "manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    from .manifest import create_manifest
    manifest = create_manifest({
        "source_id": request.source_id,
        "dataset_type": request.dataset_type,
        "requested_range": f"{request.start}..{request.end}",
        "status": "PARTIAL" if errors else "SUCCESS",
        "records_seen": records_seen,
        "records_written": records_written,
        "partitions_seen": partitions_seen,
        "bytes_downloaded": bytes_downloaded,
        "checksum": checksum,
        "errors": errors,
        "coverage_notes": "bounded sample import",
    }, manifest_dir / "manifest_{}.json".format(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")))

    status = "PARTIAL" if errors else ("NO_DATA" if records_written == 0 and partitions_seen == 0 else "SUCCESS")
    if records_written == 0 and partitions_seen > 0 and not errors:
        status = "NO_DATA"
    return ImportResult(
        status=status,
        source_id=request.source_id,
        dataset_type=request.dataset_type,
        requested_range=f"{request.start}..{request.end}",
        records_seen=records_seen,
        records_written=records_written,
        partitions_seen=partitions_seen,
        bytes_downloaded=bytes_downloaded,
        checksum=checksum,
        started_at=started,
        finished_at=datetime.now(timezone.utc).isoformat(),
        errors=errors,
        coverage_notes="bounded import",
        manifest_id=manifest.get("manifest_id"),
    )
