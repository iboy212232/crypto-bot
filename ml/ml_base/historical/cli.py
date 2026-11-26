"""CLI for historical data import (separate from trading runtime)."""

import argparse
import json
import os
import sys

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

    if args.cmd == "verify":
        print("verify: not implemented beyond checkpoint listing")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
