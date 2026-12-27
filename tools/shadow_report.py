"""Shadow-live report: whether paper is more optimistic than the real Jupiter quotes.

Usage: python tools/shadow_report.py [file.jsonl]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import shadow  # noqa: E402


def fmt(v):
    return "-" if v is None else f"{v:.2f}"


def main(argv):
    path = argv[1] if len(argv) > 1 else shadow.SHADOW_FILE
    s = shadow.summarize(shadow.load_rows(path))
    print(f"Rows: {s['n']} | no route: {s['no_route']} | limit API: {s['rate_limited']}")
    print(f"Slippage gap (paper - quote), pp: median {fmt(s['median_gap_pct'])}, "
          f"p90 (worse side) {fmt(s['p90_gap_pct'])}")
    sw = s["share_quote_worse"]
    print(f"Quote worse than paper: {'-' if sw is None else f'{sw:.0%}'}")
    if sw is not None and sw > 0.5:
        print("VERDICT: paper looks too optimistic - do not go live.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
