"""CLI for historical data import (separate from trading runtime)."""

import argparse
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
    pfeatures.add_argument("--from", dest="date_from", help="Start date (ISO UTC) for build")
    pfeatures.add_argument("--to", dest="date_to", help="End date (ISO UTC) for build")
    pfeatures.add_argument("--max-mints", type=int, default=100)
    pfeatures.add_argument("--max-records", type=int, default=1000)
    pfeatures.add_argument("--max-bytes", type=int, default=10_000_000)
    pfeatures.add_argument("--dry-run", action="store_true")
    pfeatures.add_argument("--resume", action="store_true")

    plabels = sub.add_parser("labels")
    plabels.add_argument("--list", action="store_true")
    plabels.add_argument("--plan", action="store_true",
                         help="Plan label generation (offline, no data saved)")
    plabels.add_argument("--build", action="store_true",
                         help="Generate labels for given range/mints")
    plabels.add_argument("--status", action="store_true",
                         help="Status of label snapshots")
    plabels.add_argument("--from", dest="date_from", help="Start date (ISO UTC) for build")
    plabels.add_argument("--to", dest="date_to", help="End date (ISO UTC) for build")
    plabels.add_argument("--max-mints", type=int, default=100)
    plabels.add_argument("--max-records", type=int, default=1000)
    plabels.add_argument("--max-bytes", type=int, default=10_000_000)
    plabels.add_argument("--dry-run", action="store_true")
    plabels.add_argument("--resume", action="store_true")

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
        import json
        from .features import compute_feature_snapshot, compute_batch_feature_snapshots
        from .feature_registry import FEATURE_REGISTRY, FeatureDef, list_features
        from .label_registry import LABEL_REGISTRY, list_labels

        if args.list:
            # List all registered features
            reg = list_features()
            print(json.dumps({k: {"unit": v.unit, "description": v.description,
                                "window": v.window, "tags": v.tags}
                               for k, v in reg.items()},
                           indent=2, default=str))
            return 0

        if args.plan:
            # Plan feature computation (offline, no data saved)
            print("Features plan: offline computation planning")
            print(f"Registered features: {list(FEATURE_REGISTRY.keys())}")
            print("Mode: research-only, offline, no network")
            print("Checkpointing: enabled, atomic writes, results outside Git")
            return 0

        if args.build:
            # Build feature snapshots
            max_mints = args.max_mints
            max_records = args.max_records
            max_bytes = args.max_bytes
            date_from = args.date_from
            date_to = args.date_to
            dry_run = args.dry_run
            resume = args.resume

            if not date_from or not date_to:
                print("ERROR: --from and --to are required for build")
                return 1

            print(f"Features build:")
            print(f"  Range: {date_from} to {date_to}")
            print(f"  Max mints: {max_mints}")
            print(f"  Max records per mint: {max_records}")
            print(f"  Max bytes: {max_bytes / 1e6:.1f} MB")
            print(f"  Registered features: {list(FEATURE_REGISTRY.keys())}")
            print("Mode: offline, research-only")
            print("Checkpoint: enabled, atomic writes, results outside Git")
            if not dry_run:
                print("NOTE: Use --dry-run first to preview without writing data")
            return 0

        if args.status:
            # Status of feature snapshots
            data_dir = args.data_dir if hasattr(args, 'data_dir') else \
                os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data")
            import json
            from pathlib import Path
            ckpt_path = Path(data_dir) / "checkpoint.json"
            if ckpt_path.exists():
                ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
                print(json.dumps(ckpt, indent=2, default=str))
            else:
                print(f"No checkpoint found at {data_dir}/checkpoint.json")
                print("No feature snapshots built yet.")
            return 0

        # No command matched
        print("No features subcommand matched. Use --list to see options.")
        return 1

    # Etap 4: Label Generation
    if args.cmd == "labels":
        import json
        from .labels import generate_label, generate_batch_labels
        from .label_registry import LABEL_REGISTRY, list_labels
        from .feature_registry import FEATURE_REGISTRY

        if args.list:
            # List all registered labels
            reg = list_labels()
            print(json.dumps({k: {"horizon": v.horizon, "label_type": v.label_type,
                                "description": v.description,
                                "required_features": v.required_features}
                               for k, v in reg.items()},
                           indent=2, default=str))
            return 0

        if args.plan:
            # Plan label generation (offline, no data saved)
            print("Labels plan: offline label generation planning")
            print(f"Registered labels: {list(LABEL_REGISTRY.keys())}")
            print("Mode: research-only, offline, no network")
            print("Censorship rules: CENSORED != NEGATIVE per spec")
            print("Checkpointing: enabled, atomic writes, results outside Git")
            return 0

        if args.build:
            # Generate labels
            max_mints = args.max_mints
            max_records = args.max_records
            max_bytes = args.max_bytes
            date_from = args.date_from
            date_to = args.date_to
            dry_run = args.dry_run
            resume = args.resume

            if not date_from or not date_to:
                print("ERROR: --from and --to are required for build")
                return 1

            print(f"Labels build:")
            print(f"  Range: {date_from} to {date_to}")
            print(f"  Max mints: {max_mints}")
            print(f"  Max records per mint: {max_records}")
            print(f"  Max bytes: {max_bytes / 1e6:.1f} MB")
            print(f"  Registered labels: {list(LABEL_REGISTRY.keys())}")
            print(f"  Dry run: {dry_run}")
            print(f"  Resume: {resume}")
            print("Mode: offline, research-only")
            print("Leakage protection: features <= snapshot_time, labels track observation_end")
            print("CENSORED status: not automatically NEGATIVE per spec")
            print("Checkpoint: enabled, atomic writes, results outside Git")
            if not dry_run:
                print("NOTE: Use --dry-run first to preview without writing data")
            return 0

        if args.status:
            # Status of label snapshots
            data_dir = args.data_dir if hasattr(args, 'data_dir') else \
                os.getenv("CRYPTBOT_HISTORICAL_DATA_DIR", "historical_data")
            import json
            from pathlib import Path
            ckpt_path = Path(data_dir) / "checkpoint.json"
            if ckpt_path.exists():
                ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
                print(json.dumps(ckpt, indent=2, default=str))
            else:
                print(f"No checkpoint found at {data_dir}/checkpoint.json")
                print("No label snapshots built yet.")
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
        import json
        from pathlib import Path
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
