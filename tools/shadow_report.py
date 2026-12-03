"""Raport shadow-live: czy papier jest bardziej optymistyczny niż prawdziwe wyceny Jupitera.

Użycie: python tools/shadow_report.py [plik.jsonl]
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
    print(f"Wiersze: {s['n']} | brak trasy: {s['no_route']} | limit API: {s['rate_limited']}")
    print(f"Luka poślizgu (papier - wycena), pkt %: mediana {fmt(s['median_gap_pct'])}, "
          f"p90 (gorsza strona) {fmt(s['p90_gap_pct'])}")
    sw = s["share_quote_worse"]
    print(f"Wycena gorsza niż papier: {'-' if sw is None else f'{sw:.0%}'}")
    if sw is not None and sw > 0.5:
        print("WERDYKT: papier wygląda zbyt optymistycznie - nie przechodź na live.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
