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

    lookups = request.filters.get("lookups") if isinstance(request.filters, dict) else None
    if lookups:
        records_seen = 0
        records_written = 0
        partitions_seen = 0
        errors = []
        for lk in lookups[:request.max_requests]:
            if partitions_seen >= request.max_partitions:
                break
            if records_written >= request.max_records:
                break
            partitions_seen += 1
            path = lk if isinstance(lk, str) else (lk.get("path") if isinstance(lk, dict) else None)
            if not path:
                errors.append("missing lookup path")
                continue
            try:
                body, status = adapter.fetch_lookup(path, request)
            except Exception as e:
                errors.append(str(e))
                continue
            if status != "OK":
                errors.append(status)
                if status == "RATE_LIMITED":
                    break
                continue
            records_seen += 1
            records_written += 1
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
            "errors": errors,
            "coverage_notes": "lookup mode",
        }, manifest_dir / "manifest_{}.json".format(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")))
        status = "PARTIAL" if errors else ("SUCCESS" if records_written > 0 else "NO_DATA")
        return ImportResult(
            status=status,
            source_id=request.source_id,
            dataset_type=request.dataset_type,
            requested_range=f"{request.start}..{request.end}",
            records_seen=records_seen,
            records_written=records_written,
            partitions_seen=partitions_seen,
            bytes_downloaded=0,
            checksum=None,
            started_at=started,
            finished_at=datetime.now(timezone.utc).isoformat(),
            errors=errors,
            coverage_notes="lookup mode",
            manifest_id=manifest.get("manifest_id"),
        )

    plan = adapter.plan(request)
    partitions = plan.get("partitions", [])[:request.max_partitions]

    for part in partitions:
        key = str(part) if not isinstance(part, dict) else (part.get("id") or part.get("name") or str(part))
        if is_completed(ckpt, key, data_dir=data_dir):
            continue
        if partitions_seen >= request.max_partitions:
            break
        if records_written >= request.max_records:
            break
        if bytes_downloaded >= request.max_bytes:
            break
        partitions_seen += 1
        if partitions_seen > request.max_partitions:
            break
        mark_partition(ckpt, key, "running")
        save_checkpoint(data_dir, ckpt)
        try:
            from .retry import retry_call, is_transient
            def _fetch(part=part):
                try:
                    raw, status = adapter.fetch_partition(part, request)
                    ok = (status == "OK")
                    code = 200 if ok else (429 if status == "RATE_LIMITED" else 500)
                    if status in ("NO_DATA",):
                        code = 404
                    return ok, code, (raw, status), None
                except Exception as e:
                    return False, None, None, e
            ok, code, result, exc = retry_call(_fetch, max_attempts=3, sleep_fn=lambda x: None)
            if exc is not None:
                raise exc
            raw, status = result if result is not None else (None, "SOURCE_ERROR")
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
