"""Shadow-live: obok każdej pozycji papierowej zapisujemy prawdziwą wycenę Jupitera (bez portfela)."""

import json
import os
import statistics
import threading
import time


def default_file():
    """Obok pliku stanu: w kontenerze to wolumen, więc dane przeżywają jego odtworzenie."""
    return os.getenv("DEX_SHADOW_FILE") or os.path.join(
        os.path.dirname(os.getenv("DEX_STATE_FILE", "")), "dex_shadow.jsonl")


SHADOW_FILE = default_file()
_lock = threading.Lock()


def _quote_fields(quote):
    """(status, impact_pct, out_amount, quote_age_ms) z QuoteResult.to_dict()."""
    return (quote.get("status"), quote.get("price_impact_pct"),
            quote.get("out_amount_raw"), quote.get("quote_age_ms"))


def build_row(kind, position_id, mint, arm, sol_amount, paper_slip_pct, quote,
              error=None, ts=None):
    status, impact, out, age = _quote_fields(quote) if quote else ("ERROR", None, None, None)
    ok = status == "OK" and impact is not None
    return dict(ts=time.time() if ts is None else ts, kind=kind, position_id=position_id,
                mint=mint, arm=arm, sol_amount=sol_amount, paper_slip_pct=paper_slip_pct,
                status=status, impact_pct=impact if ok else None, out_amount=out,
                quote_age_ms=age,
                gap_pct=(paper_slip_pct - impact) if ok else None, error=error)


def append_row(row, path=None):
    with _lock, open(path or SHADOW_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def load_rows(path=None):
    rows = []
    try:
        with open(path or SHADOW_FILE, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue  # uszkodzona linia (np. przerwany zapis)
    except OSError:
        pass
    return rows


def summarize(rows):
    gaps = sorted(r["gap_pct"] for r in rows if r.get("gap_pct") is not None)
    worse = sum(1 for r in rows if r.get("gap_pct") is not None and r["gap_pct"] < 0)
    return dict(
        n=len(rows),
        no_route=sum(1 for r in rows if r.get("status") == "NO_ROUTE"),
        rate_limited=sum(1 for r in rows if r.get("status") == "RATE_LIMITED"),
        median_gap_pct=statistics.median(gaps) if gaps else None,
        # p90 po "gorszej" stronie: 10. percentyl luki (najbardziej ujemne wartości)
        p90_gap_pct=gaps[int(0.1 * (len(gaps) - 1))] if gaps else None,
        share_quote_worse=(worse / len(gaps)) if gaps else None)


SOL_MINT = "So11111111111111111111111111111111111111112"


def record_entry_quote(adapter, position_id, mint, arm, sol_amount, paper_slip_pct, path=None):
    """Pyta adapter o wycenę SOL -> token i zapisuje wiersz. Nigdy nie rzuca wyjątku."""
    try:
        try:
            res = adapter.quote(SOL_MINT, mint, int(sol_amount * 1e9))
            quote = res.to_dict() if hasattr(res, "to_dict") else dict(res)
            row = build_row("entry", position_id, mint, arm, sol_amount, paper_slip_pct, quote)
        except Exception as e:
            row = build_row("entry", position_id, mint, arm, sol_amount, paper_slip_pct, None,
                            error=str(e)[:200])
        append_row(row, path)
        return row
    except Exception:
        return None
