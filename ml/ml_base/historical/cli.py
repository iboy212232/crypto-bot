"""CLI for historical data import (separate from trading runtime)."""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from .contracts import ImportRequest
from .adapters.solarchive import SolArchiveAdapter
from .adapters.pumpdata import PumpdataAdapter
from .import_manager import run_import
from .checkpoint import load_checkpoint


def _make_adapter(source):
    if source == "solarchive":
        return SolArchiveAdapter()
    if source == "pumpdata":
        return PumpdataAdapter()
    raise ValueError("unknown source: " + source)



def _extract_records(data):
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        for key in ("records", "data", "events", "items"):
            if isinstance(data.get(key), list):
                # if events list contains raw events not records, wrap?
                val = data.get(key)
                if val and isinstance(val[0], dict) and ("mint" in val[0] or "events" in val[0]):
                    return [r for r in val if isinstance(r, dict)]
        # single record?
        if "mint" in data:
            return [data]
    return []


def _read_json_or_jsonl(path):
    text = path.read_text(encoding="utf-8")
    # try json
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return [data]
    except Exception:
        pass
    # jsonl
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description="CryptoBot historical data CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    ps = sub.add_parser("sources")
    ps.add_argument("--json", action="store_true")

    pp = sub.add_parser("plan")
    pp.add_argument("--source", required=True)
    pp.add_argument("--dataset", required=True)
    pp.add_argument("--start", required=True)
    pp.add_argument("--end", required=True)
    pp.add_argument("--max-partitions", type=int, default=1)
    pp.add_argument("--max-records", type=int, default=100)
    pp.add_argument("--max-bytes", type=int, default=10_000_000)

    psa = sub.add_parser("sample")
    psa.add_argument("--source", required=True)
    psa.add_argument("--dataset", required=True)
    psa.add_argument("--start", required=True)
    psa.add_argument("--end", required=True)
    psa.add_argument("--max-partitions", type=int, default=1)
    psa.add_argument("--max-records", type=int, default=100)
    psa.add_argument("--max-bytes", type=int, default=10_000_000)
    psa.add_argument("--allow-network", action="store_true")
    psa.add_argument("--target-dir")

    pst = sub.add_parser("status")
    pst.add_argument("--data-dir", default=os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data"))

    pd_ = sub.add_parser("discover")
    pd_.add_argument("--input")

    ppr = sub.add_parser("protocols")
    ppr.add_argument("--input")

    pcov = sub.add_parser("coverage")
    pcov.add_argument("--input")

    # Etap 4: Feature Engineering + Label Generation
    pfeatures = sub.add_parser("features")
    pfeatures.add_argument("--list", action="store_true")
    pfeatures.add_argument("--plan", action="store_true",
                           help="Plan feature computation (offline, no data saved)")
    pfeatures.add_argument("--build", action="store_true",
                           help="Build feature snapshots for given range/mints")
    pfeatures.add_argument("--status", action="store_true",
                           help="Status of feature snapshots")
    pfeatures.add_argument("--input", help="Input normalized events JSON")
    pfeatures.add_argument("--output", help="Output feature snapshots path")
    pfeatures.add_argument("--from", dest="date_from", help="Start date (ISO UTC) for build")
    pfeatures.add_argument("--to", dest="date_to", help="End date (ISO UTC) for build")
    pfeatures.add_argument("--max-mints", type=int, default=100)
    pfeatures.add_argument("--max-records", type=int, default=1000)
    pfeatures.add_argument("--max-bytes", type=int, default=10_000_000)
    pfeatures.add_argument("--dry-run", action="store_true")
    pfeatures.add_argument("--resume", action="store_true")
    pfeatures.add_argument("--data-dir", default=os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data"))

    plabels = sub.add_parser("labels")
    plabels.add_argument("--list", action="store_true")
    plabels.add_argument("--plan", action="store_true",
                         help="Plan label generation (offline, no data saved)")
    plabels.add_argument("--build", action="store_true",
                         help="Generate labels for given range/mints")
    plabels.add_argument("--status", action="store_true",
                         help="Status of label snapshots")
    plabels.add_argument("--input", help="Input normalized events JSON")
    plabels.add_argument("--feature-snapshots", dest="feature_snapshots", help="Feature snapshots JSON/JSONL path")
    plabels.add_argument("--output", help="Output labels path")
    plabels.add_argument("--from", dest="date_from", help="Start date (ISO UTC) for build")
    plabels.add_argument("--to", dest="date_to", help="End date (ISO UTC) for build")
    plabels.add_argument("--max-mints", type=int, default=100)
    plabels.add_argument("--max-records", type=int, default=1000)
    plabels.add_argument("--max-bytes", type=int, default=10_000_000)
    plabels.add_argument("--dry-run", action="store_true")
    plabels.add_argument("--resume", action="store_true")
    plabels.add_argument("--data-dir", default=os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data"))

    pn = sub.add_parser("normalize")
    pn.add_argument("--input", required=True)
    pn.add_argument("--source", default="unknown")
    pn.add_argument("--output")

    prl = sub.add_parser("reconstruct-lifecycle")
    prl.add_argument("--input", required=True)
    prl.add_argument("--output")

    pq = sub.add_parser("quality")
    pq.add_argument("--input", required=True)

    pstt = sub.add_parser("show-token-timeline")
    pstt.add_argument("--input", required=True)
    pstt.add_argument("--mint", required=True)

    pv = sub.add_parser("verify")
    pv.add_argument("--data-dir", default=os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data"))

    args = p.parse_args(argv)

    if args.cmd == "sources":
        from .adapters.solarchive import SolArchiveAdapter
        from .adapters.pumpdata import PumpdataAdapter
        descs = [SolArchiveAdapter().describe(), PumpdataAdapter().describe()]
        if args.json:
            print(json.dumps([d.to_dict() for d in descs], indent=2))
        else:
            for d in descs:
                print(d.source_id, "-", d.source_name, "-", d.access_tier)
        return 0

    if args.cmd == "plan":
        req = ImportRequest(
            source_id=args.source, dataset_type=args.dataset,
            start=args.start, end=args.end,
            max_partitions=args.max_partitions, max_records=args.max_records,
            max_bytes=args.max_bytes, dry_run=True, allow_network=False,
        )
        adapter = _make_adapter(args.source)
        plan = adapter.plan(req)
        print(json.dumps(plan, indent=2, default=str))
        return 0

    if args.cmd == "sample":
        req = ImportRequest(
            source_id=args.source, dataset_type=args.dataset,
            start=args.start, end=args.end,
            max_partitions=args.max_partitions, max_records=args.max_records,
            max_bytes=args.max_bytes, dry_run=False,
            allow_network=args.allow_network, sample=True,
            target_dir=args.target_dir,
        )
        adapter = _make_adapter(args.source)
        res = run_import(adapter, req)
        print(json.dumps(res.to_dict(), indent=2, default=str))
        return 0

    if args.cmd == "status":
        ckpt = load_checkpoint(args.data_dir)
        print(json.dumps(ckpt, indent=2, default=str))
        return 0

    if args.cmd == "discover":
        import json as _j
        from .discovery import DiscoveryEngine
        # read input json file if provided
        data = []
        if args.input:
            data = json.loads(Path(args.input).read_text(encoding="utf-8"))
        engine = DiscoveryEngine()
        for rec in data:
            if rec.get("record_type") == "token":
                engine.ingest_token_candidate(rec)
            elif rec.get("record_type") == "protocol":
                engine.ingest_protocol(rec)
            elif rec.get("record_type") == "pool":
                engine.ingest_pool(rec)
            elif rec.get("record_type") == "edge":
                engine.add_edge(rec.get("edge_type"), rec.get("from_id"), rec.get("to_id"),
                                status=rec.get("status", "UNKNOWN"), source=rec.get("source"),
                                evidence=rec.get("evidence"))
        print(json.dumps(engine.export(), indent=2, default=str))
        return 0

    if args.cmd == "protocols":
        from .discovery import ProtocolRegistry
        # default empty registry; optionally load from file
        reg = ProtocolRegistry()
        if args.input:
            data = json.loads(Path(args.input).read_text(encoding="utf-8"))
            for rec in data:
                reg.register(__import__("ml.ml_base.historical.discovery", fromlist=["ProtocolRecord"]).ProtocolRecord(**rec))
        print(json.dumps([p.to_dict() for p in reg.all()], indent=2, default=str))
        return 0

    if args.cmd == "coverage":
        import json as _j
        from .discovery import build_coverage, coverage_summary
        data = []
        if args.input:
            data = json.loads(Path(args.input).read_text(encoding="utf-8"))
        matrix = build_coverage(data)
        summary = coverage_summary(matrix)
        print(json.dumps({"matrix": matrix, "summary": summary}, indent=2, default=str))
        return 0

    if args.cmd == "normalize":
        from .normalization import normalize_batch
        data = json.loads(Path(args.input).read_text(encoding="utf-8"))
        events, report = normalize_batch(data, source_id=args.source)
        out = {"events": [e.to_dict() for e in events], "report": report}
        if args.output:
            Path(args.output).write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
        else:
            print(json.dumps({"count": len(events), "report": report}, indent=2, default=str))
        return 0

    if args.cmd == "reconstruct-lifecycle":
        from .normalization import normalize_batch, reconstruct_lifecycle
        data = json.loads(Path(args.input).read_text(encoding="utf-8"))
        events, report = normalize_batch(data)
        result = reconstruct_lifecycle(events)
        if args.output:
            Path(args.output).write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
        else:
            print(json.dumps({"timelines": {k: v for k, v in list(result["timelines"].items())[:5]}, "edges": result["edges"]}, indent=2, default=str))
        return 0

    if args.cmd == "quality":
        from .normalization import normalize_batch, quality_report
        data = json.loads(Path(args.input).read_text(encoding="utf-8"))
        events, report = normalize_batch(data)
        qr = quality_report(events, report.get("rejected_details"))
        print(json.dumps(qr, indent=2, default=str))
        return 0

    # Etap 4: Feature Engineering
    if args.cmd == "features":
        from .features import compute_batch_feature_snapshots
        from .feature_registry import FEATURE_REGISTRY, list_features
        from .checkpoint import load_checkpoint, save_checkpoint, mark_partition
        from .normalization import normalize_batch

        if args.list:
            reg = list_features()
            print(json.dumps({k: {"unit": v.unit, "description": v.description,
                                "window": v.window, "tags": v.tags,
                                "implementation_status": getattr(v, "implementation_status", "UNKNOWN")}
                               for k, v in reg.items()},
                           indent=2, default=str))
            return 0

        if args.plan:
            data = []
            if args.input:
                try:
                    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
                except Exception as e:
                    print("ERROR reading input:", e)
                    return 1
            records = _extract_records(data)
            print(json.dumps({
                "mode": "plan",
                "input_records": len(records),
                "mints": len({r.get("mint") for r in records if r.get("mint")}),
                "max_mints": args.max_mints,
                "max_records": args.max_records,
                "max_bytes": args.max_bytes,
                "date_from": args.date_from,
                "date_to": args.date_to,
                "features": list(FEATURE_REGISTRY.keys()),
            }, indent=2, default=str))
            return 0

        if args.status:
            data_dir = getattr(args, "data_dir", None) or os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data")
            ckpt_name = "feature_checkpoint.json"
            ckpt_path = Path(data_dir) / ckpt_name
            if ckpt_path.exists():
                ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
                print(json.dumps(ckpt, indent=2, default=str))
            else:
                print(f"No feature checkpoint found at {ckpt_path}")
            return 0

        if args.build:
            date_from = args.date_from
            date_to = args.date_to
            # validate date range and limits
            if not date_from or not date_to:
                print("ERROR: --from and --to are required for build")
                return 1
            from .time_utils import parse_utc as _pu
            dt_from = _pu(date_from)
            dt_to = _pu(date_to)
            if dt_from is None or dt_to is None:
                print("ERROR: invalid --from/--to datetime")
                return 1
            if dt_from > dt_to:
                print("ERROR: --from must be <= --to")
                return 1
            if args.max_mints <= 0 or args.max_records <= 0 or args.max_bytes <= 0:
                print("ERROR: max-mints, max-records and max-bytes must be > 0")
                return 1
            if not args.input:
                print("ERROR: --input is required for build")
                return 1
            input_path = Path(args.input)
            if not input_path.exists():
                print(f"ERROR: input not found: {input_path}")
                return 1
            if input_path.stat().st_size > args.max_bytes:
                print("ERROR: input exceeds --max-bytes")
                return 1
            try:
                data = json.loads(input_path.read_text(encoding="utf-8"))
            except Exception as e:
                print("ERROR reading input:", e)
                return 1
            records = _extract_records(data)
            input_checksum = None
            try:
                from .checksum import sha256_file
                input_checksum = sha256_file(input_path)
            except Exception:
                input_checksum = None

            # enforce max_mints
            mints = []
            seen = set()
            for r in records:
                m = r.get("mint")
                if m not in seen:
                    seen.add(m)
                    mints.append(m)
            if len(mints) > args.max_mints:
                allowed = set(mints[:args.max_mints])
                records = [r for r in records if r.get("mint") in allowed]

            # date filtering: filter records by snapshot_time if present
            filtered_records = []
            for r in records:
                st = r.get("snapshot_time")
                if st is not None:
                    sdt = _pu(st)
                    if sdt is not None and (sdt < dt_from or sdt > dt_to):
                        continue
                filtered_records.append(r)
            records = filtered_records

            # enforce max_records (total events)
            total_events = 0
            filtered = []
            for r in records:
                evs = r.get("events", []) or []
                if total_events + len(evs) > args.max_records:
                    remaining = args.max_records - total_events
                    if remaining <= 0:
                        break
                    r = dict(r)
                    r["events"] = evs[:remaining]
                    evs = r["events"]
                total_events += len(evs)
                filtered.append(r)
            records = filtered

            # point-in-time filtering of events per record/snapshot
            # snapshot_time defaults to date_to for records without snapshot_time
            for r in records:
                if r.get("snapshot_time") is None:
                    r["snapshot_time"] = date_to

            dry_run = bool(args.dry_run)
            resume = bool(args.resume)

            output_path = Path(args.output) if args.output else Path("feature_snapshots.jsonl")
            ckpt_dir = output_path.parent if args.output else Path(os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data"))
            ckpt_path = ckpt_dir / "feature_checkpoint.json"

            ckpt = {}
            if ckpt_path.exists():
                try:
                    ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
                except Exception:
                    ckpt = {}

            # resume validation
            results = []
            if resume:
                if not output_path.exists():
                    print("ERROR: --resume specified but output file not found")
                    return 1
                # validate checkpoint
                if ckpt.get("input_checksum") is not None and input_checksum is not None:
                    if ckpt.get("input_checksum") != input_checksum:
                        print("ERROR: checkpoint input checksum mismatch")
                        return 1
                if ckpt.get("date_from") is not None and str(ckpt.get("date_from")) != str(date_from):
                    print("ERROR: checkpoint date_from mismatch")
                    return 1
                if ckpt.get("date_to") is not None and str(ckpt.get("date_to")) != str(date_to):
                    print("ERROR: checkpoint date_to mismatch")
                    return 1
                # load existing
                try:
                    for line in output_path.read_text(encoding="utf-8").splitlines():
                        if line.strip():
                            results.append(json.loads(line))
                except Exception:
                    print("ERROR: failed to read existing output for resume")
                    return 1
                # validate output checksum if checkpoint has it
                info = (ckpt.get("partitions") or {}).get("features_build", {})
                if info.get("checksum"):
                    try:
                        from .checksum import sha256_file
                        if sha256_file(output_path) != info.get("checksum"):
                            print("ERROR: output checksum mismatch for resume")
                            return 1
                    except Exception:
                        pass
                # if resume and results loaded, skip computation
            if not results:
                snapshot_times = {r.get("mint"): r.get("snapshot_time", date_to) for r in records if r.get("mint") is not None}
                results = compute_batch_feature_snapshots(
                    records,
                    snapshot_times=snapshot_times,
                    normalizer_version="1.0.0",
                )
                # post-filter by date range on snapshot_time
                filtered_results = []
                for res in results:
                    st = res.get("snapshot_time")
                    sdt = _pu(st) if st is not None else None
                    if sdt is not None and (sdt < dt_from or sdt > dt_to):
                        continue
                    filtered_results.append(res)
                results = filtered_results

            if dry_run:
                print(json.dumps({"dry_run": True, "records": len(records), "snapshots": len(results), "sample": results[:1]}, indent=2, default=str))
                return 0

            # atomic write
            ckpt_dir.mkdir(parents=True, exist_ok=True)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = output_path.with_suffix(output_path.suffix + ".tmp")
            with tmp.open("w", encoding="utf-8") as f:
                for r in results:
                    f.write(json.dumps(r, default=str) + "\n")
            os.replace(tmp, output_path)

            # checkpoint + manifest
            from .checksum import sha256_file
            checksum = sha256_file(output_path)
            state = ckpt or {}
            state.setdefault("partitions", {})
            state["input_checksum"] = input_checksum
            state["date_from"] = date_from
            state["date_to"] = date_to
            mark_partition(state, "features_build", "completed", path=str(output_path), size=output_path.stat().st_size, checksum=checksum, records=len(results))
            save_checkpoint(str(ckpt_dir), state)
            (ckpt_dir / "feature_checkpoint.json").write_text(json.dumps(state, default=str, indent=2), encoding="utf-8")

            manifest_dir = ckpt_dir / "manifests"
            manifest_dir.mkdir(parents=True, exist_ok=True)
            manifest = {
                "manifest_id": "features_" + hashlib.sha256(str(output_path).encode()).hexdigest()[:12],
                "schema_version": 1,
                "input_checksum": input_checksum,
                "date_from": date_from,
                "date_to": date_to,
                "files": [{"path": str(output_path), "size": output_path.stat().st_size, "checksum": checksum}],
            }
            (manifest_dir / (manifest["manifest_id"] + ".json")).write_text(json.dumps(manifest, default=str, indent=2), encoding="utf-8")

            print(json.dumps({"status": "completed", "input_records": len(records), "records_in_range": len(results), "generated": len(results), "skipped": 0, "errors": 0, "output": str(output_path), "snapshots": len(results), "checksum": checksum}, indent=2, default=str))
            return 0

        # No command matched
        print("No features subcommand matched. Use --list to see options.")
        return 1

    # Etap 4: Label Generation
    if args.cmd == "labels":
        from .labels import generate_batch_labels
        from .label_registry import LABEL_REGISTRY, list_labels

        if args.list:
            reg = list_labels()
            print(json.dumps({k: {"horizon": v.horizon, "label_type": v.label_type,
                                "description": v.description,
                                "required_features": v.required_features,
                                "implementation_status": getattr(v, "implementation_status", "UNKNOWN")}
                               for k, v in reg.items()},
                           indent=2, default=str))
            return 0

        if args.plan:
            data = []
            if args.input:
                try:
                    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
                except Exception as e:
                    print("ERROR reading input:", e)
                    return 1
            records = _extract_records(data)
            print(json.dumps({
                "mode": "plan",
                "input_records": len(records),
                "mints": len({r.get("mint") for r in records if r.get("mint")}),
                "max_mints": args.max_mints,
                "max_records": args.max_records,
                "max_bytes": args.max_bytes,
                "date_from": args.date_from,
                "date_to": args.date_to,
                "labels": list(LABEL_REGISTRY.keys()),
            }, indent=2, default=str))
            return 0

        if args.status:
            data_dir = getattr(args, "data_dir", None) or os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data")
            ckpt_path = Path(data_dir) / "label_checkpoint.json"
            if ckpt_path.exists():
                ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
                print(json.dumps(ckpt, indent=2, default=str))
            else:
                print(f"No label checkpoint found at {ckpt_path}")
            return 0

        if args.build:
            date_from = args.date_from
            date_to = args.date_to
            if not date_from or not date_to:
                print("ERROR: --from and --to are required for build")
                return 1
            from .time_utils import parse_utc as _pu
            dt_from = _pu(date_from)
            dt_to = _pu(date_to)
            if dt_from is None or dt_to is None:
                print("ERROR: invalid --from/--to datetime")
                return 1
            if dt_from > dt_to:
                print("ERROR: --from must be <= --to")
                return 1
            if args.max_mints <= 0 or args.max_records <= 0 or args.max_bytes <= 0:
                print("ERROR: max-mints, max-records and max-bytes must be > 0")
                return 1
            if not args.input:
                print("ERROR: --input is required for build")
                return 1
            input_path = Path(args.input)
            if not input_path.exists():
                print(f"ERROR: input not found: {input_path}")
                return 1
            if input_path.stat().st_size > args.max_bytes:
                print("ERROR: input exceeds --max-bytes")
                return 1
            try:
                data = json.loads(input_path.read_text(encoding="utf-8"))
            except Exception as e:
                print("ERROR reading input:", e)
                return 1
            records = _extract_records(data)
            try:
                from .checksum import sha256_file
                input_checksum = sha256_file(input_path)
            except Exception:
                input_checksum = None

            mints = []
            seen = set()
            for r in records:
                m = r.get("mint")
                if m not in seen:
                    seen.add(m)
                    mints.append(m)
            if len(mints) > args.max_mints:
                allowed = set(mints[:args.max_mints])
                records = [r for r in records if r.get("mint") in allowed]

            # date filtering on snapshot_time/record
            filtered_records = []
            for r in records:
                st = r.get("snapshot_time")
                if st is not None:
                    sdt = _pu(st)
                    if sdt is not None and (sdt < dt_from or sdt > dt_to):
                        continue
                filtered_records.append(r)
            records = filtered_records

            # max_records enforcement
            total_events = 0
            filtered = []
            for r in records:
                evs = r.get("events", []) or []
                if total_events + len(evs) > args.max_records:
                    remaining = args.max_records - total_events
                    if remaining <= 0:
                        break
                    r = dict(r)
                    r["events"] = evs[:remaining]
                    evs = r["events"]
                total_events += len(evs)
                filtered.append(r)
            records = filtered

            for r in records:
                if r.get("snapshot_time") is None:
                    r["snapshot_time"] = date_to

            # load feature snapshots if provided
            feature_snapshots = None
            fs_path = getattr(args, "feature_snapshots", None)
            if fs_path:
                p = Path(fs_path)
                if p.exists():
                    feature_snapshots = _read_json_or_jsonl(p)

            dry_run = bool(args.dry_run)
            resume = bool(args.resume)

            output_path = Path(args.output) if args.output else Path("labels.jsonl")
            ckpt_dir = output_path.parent if args.output else Path(os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data"))
            ckpt_path = ckpt_dir / "label_checkpoint.json"

            ckpt = {}
            if ckpt_path.exists():
                try:
                    ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
                except Exception:
                    ckpt = {}

            # resume validation
            results = []
            if resume:
                if not output_path.exists():
                    print("ERROR: --resume specified but output file not found")
                    return 1
                info = (ckpt.get("partitions") or {}).get("labels_build", {})
                if ckpt.get("input_checksum") is not None and input_checksum is not None:
                    if ckpt.get("input_checksum") != input_checksum:
                        print("ERROR: checkpoint input checksum mismatch")
                        return 1
                if ckpt.get("date_from") is not None and str(ckpt.get("date_from")) != str(date_from):
                    print("ERROR: checkpoint date_from mismatch")
                    return 1
                if ckpt.get("date_to") is not None and str(ckpt.get("date_to")) != str(date_to):
                    print("ERROR: checkpoint date_to mismatch")
                    return 1
                try:
                    for line in output_path.read_text(encoding="utf-8").splitlines():
                        if line.strip():
                            results.append(json.loads(line))
                except Exception:
                    print("ERROR: failed to read existing output for resume")
                    return 1
                if info.get("checksum"):
                    try:
                        from .checksum import sha256_file
                        if sha256_file(output_path) != info.get("checksum"):
                            print("ERROR: output checksum mismatch for resume")
                            return 1
                    except Exception:
                        pass

            if not results:
                snapshot_times = {r.get("mint"): r.get("snapshot_time", date_to) for r in records if r.get("mint") is not None}
                observation_ends = {}
                for r in records:
                    m = r.get("mint")
                    evs = r.get("events", []) or []
                    times = []
                    for e in evs:
                        t = e.get("event_time") if isinstance(e, dict) else getattr(e, "event_time", None)
                        if t is not None:
                            times.append(t)
                    if times:
                        observation_ends[m] = max(times)
                results = generate_batch_labels(
                    records,
                    snapshot_times=snapshot_times,
                    observation_ends=observation_ends,
                    normalizer_version="1.0.0",
                    label_set_version="1.0.0",
                    feature_snapshots=feature_snapshots,
                )
                # post-filter by snapshot date range
                filtered_results = []
                for res in results:
                    # labels don't have snapshot_time? they have anchor_time
                    st = res.get("anchor_time") or res.get("snapshot_time")
                    sdt = _pu(st) if st is not None else None
                    if sdt is not None and (sdt < dt_from or sdt > dt_to):
                        continue
                    filtered_results.append(res)
                results = filtered_results

            if dry_run:
                print(json.dumps({"dry_run": True, "records": len(records), "labels": len(results), "sample": results[:1]}, indent=2, default=str))
                return 0

            ckpt_dir.mkdir(parents=True, exist_ok=True)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = output_path.with_suffix(output_path.suffix + ".tmp")
            with tmp.open("w", encoding="utf-8") as f:
                for r in results:
                    f.write(json.dumps(r, default=str) + "\n")
            os.replace(tmp, output_path)

            from .checksum import sha256_file
            checksum = sha256_file(output_path)
            from .checkpoint import mark_partition as _mp, save_checkpoint as _sc
            state = ckpt or {}
            state.setdefault("partitions", {})
            state["input_checksum"] = input_checksum
            state["date_from"] = date_from
            state["date_to"] = date_to
            _mp(state, "labels_build", "completed", path=str(output_path), size=output_path.stat().st_size, checksum=checksum, records=len(results))
            _sc(str(ckpt_dir), state)
            (ckpt_dir / "label_checkpoint.json").write_text(json.dumps(state, default=str, indent=2), encoding="utf-8")

            manifest_dir = ckpt_dir / "manifests"
            manifest_dir.mkdir(parents=True, exist_ok=True)
            manifest = {
                "manifest_id": "labels_" + hashlib.sha256(str(output_path).encode()).hexdigest()[:12],
                "schema_version": 1,
                "input_checksum": input_checksum,
                "date_from": date_from,
                "date_to": date_to,
                "files": [{"path": str(output_path), "size": output_path.stat().st_size, "checksum": checksum}],
            }
            (manifest_dir / (manifest["manifest_id"] + ".json")).write_text(json.dumps(manifest, default=str, indent=2), encoding="utf-8")

            print(json.dumps({"status": "completed", "input_records": len(records), "records_in_range": len(results), "generated": len(results), "skipped": 0, "errors": 0, "output": str(output_path), "labels": len(results), "checksum": checksum}, indent=2, default=str))
            return 0

        # No command matched
        print("No labels subcommand matched. Use --list to see options.")
        return 1

    if args.cmd == "show-token-timeline":
        from .normalization import normalize_batch, reconstruct_lifecycle
        data = json.loads(Path(args.input).read_text(encoding="utf-8"))
        events, report = normalize_batch(data)
        result = reconstruct_lifecycle(events)
        tl = result["timelines"].get(args.mint)
        print(json.dumps({"mint": args.mint, "timeline": tl}, indent=2, default=str))
        return 0

    if args.cmd == "verify":
        from .checkpoint import load_checkpoint
        data_dir = Path(args.data_dir)
        errors = []
        manifests = []
        mdir = data_dir / "manifests"
        if mdir.exists():
            for mp in mdir.glob("*.json"):
                try:
                    manifests.append(json.loads(mp.read_text(encoding="utf-8")))
                except Exception as e:
                    errors.append("bad manifest {}: {}".format(mp, e))
        # check each manifest's files
        all_files = set()
        for m in manifests:
            sv = m.get("schema_version")
            if sv is not None and int(sv) != 1:
                errors.append("schema version mismatch in manifest {}".format(m.get("manifest_id")))
            for fe in m.get("files", []) or []:
                fp = Path(fe.get("path", ""))
                all_files.add(str(fp))
                if not fp.exists():
                    errors.append("missing file: {}".format(fp))
                    continue
                if fe.get("size") is not None:
                    try:
                        if fp.stat().st_size != int(fe.get("size")):
                            errors.append("size mismatch: {}".format(fp))
                    except Exception:
                        errors.append("stat error: {}".format(fp))
                if fe.get("checksum") is not None:
                    try:
                        from .checksum import sha256_file
                        if sha256_file(fp) != fe.get("checksum"):
                            errors.append("checksum mismatch: {}".format(fp))
                    except Exception as e:
                        errors.append("checksum error {}: {}".format(fp, e))
        # orphaned files in raw/
        raw_dir = data_dir / "raw"
        if raw_dir.exists():
            for fp in raw_dir.rglob("*"):
                if fp.is_file() and str(fp) not in all_files and fp.name not in ("checkpoint.json",):
                    # only flag if manifests exist (otherwise everything is orphan)
                    if manifests:
                        errors.append("orphaned file: {}".format(fp))
        # checkpoint consistency
        ckpt = load_checkpoint(args.data_dir)
        for key, info in (ckpt.get("partitions") or {}).items():
            if info.get("status") == "completed":
                pth = info.get("path")
                if pth:
                    pp = Path(pth)
                    if not pp.exists():
                        errors.append("checkpoint completed but file missing: {}".format(pth))
                    elif info.get("checksum"):
                        try:
                            from .checksum import sha256_file
                            if sha256_file(pp) != info.get("checksum"):
                                errors.append("checkpoint checksum mismatch: {}".format(pth))
                        except Exception:
                            pass
        if errors:
            for e in errors:
                print("ERROR:", e)
            return 1
        print("verify: OK ({} manifests)".format(len(manifests)))
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
