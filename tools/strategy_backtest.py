"""Backtest filtrów wejścia na eksporcie paper. Użycie: python tools/strategy_backtest.py <server_export>
CI: bootstrap z klastrami po puli (ramiona jednej puli nie są niezależne). Walk-forward: próg wybierany na
pierwszych 60% czasu, oceniany na ostatnich 40%."""
import random
import sys
from collections import defaultdict

from strategy_data import load_dataset


def parse(b):
    p = dict(x.split(":", 1) for x in (b or "").split("|")[1:] if ":" in x)
    return tuple(p.get(key) or "brak" for key in ("liq", "age", "m5"))


def feats(r):
    r["liqb"], r["ageb"], r["m5b"] = parse(r["bucket"])
    r["pump"] = r["mint"].endswith("pump")
    return r


def stats(rows):
    n = len(rows)
    if not n:
        return dict(n=0, e=0, win=0, pf=0, sum=0)
    w = sum(r["pnl_usd"] for r in rows if r["pnl_usd"] > 0)
    l = -sum(r["pnl_usd"] for r in rows if r["pnl_usd"] < 0)
    return dict(n=n, e=sum(r["pnl_usd"] for r in rows) / n, win=sum(r["pnl_usd"] > 0 for r in rows) / n,
                pf=w / l if l else float("inf"), sum=sum(r["pnl_usd"] for r in rows))


def ci(rows, key="pnl_usd", iters=2000, seed=1):
    """95% CI średniej, bootstrap po pulach."""
    g = defaultdict(list)
    for r in rows:
        g[r["pool"]].append(r[key])
    if len(g) < 5:
        return (float("nan"),) * 2
    ks = list(g)
    rnd = random.Random(seed)
    m = []
    for _ in range(iters):
        s = c = 0
        for _ in ks:
            v = g[rnd.choice(ks)]
            s += sum(v)
            c += len(v)
        m.append(s / c)
    m.sort()
    return m[int(.025 * iters)], m[int(.975 * iters)]


def line(name, rows, base=None):
    s = stats(rows)
    lo, hi = ci(rows)
    pools = len({r["pool"] for r in rows})
    return (f"{name:34s} N={s['n']:4d} pule={pools:3d} E={s['e']:+6.2f}$ [{lo:+5.2f};{hi:+5.2f}] "
            f"win={s['win']*100:4.1f}% PF={s['pf']:4.2f} suma={s['sum']:+7.0f}$")


def first_arm_per_pool(rows):
    seen, out = set(), []
    for r in rows:  # już posortowane po entry_ts
        if r["pool"] not in seen:
            seen.add(r["pool"])
            out.append(r)
    return out


def main(d):
    rows = [feats(r) for r in load_dataset(d)]
    cut = int(len(rows) * 0.6)
    train, test = rows[:cut], rows[cut:]
    sets = {
        "wszystko": lambda r: True,
        "liq>=10k": lambda r: r["liqb"] in ("10-30k", "30-100k", "100k+"),
        "liq>=30k": lambda r: r["liqb"] in ("30-100k", "100k+"),
        "age>=30m(?)": lambda r: r["ageb"] not in ("brak", "<30m"),
        "bez buy_flow": lambda r: r["arm"] != "buy_flow",
        "tylko dip_after_pump": lambda r: r["arm"] == "dip_after_pump",
        "mint=...pump": lambda r: r["pump"],
        "mint!=pump": lambda r: not r["pump"],
        "m5 30+": lambda r: r["m5b"] == "30+",
        "m5 <10": lambda r: r["m5b"] not in ("brak", "10-30", "30+"),
    }
    print("kubełki:", sorted({r["liqb"] for r in rows}), sorted({r["ageb"] for r in rows}), sorted({r["m5b"] for r in rows}))
    for title, data in (("CAŁOŚĆ", rows), ("TRAIN 60%", train), ("TEST 40%", test), ("1 ramię/pulę", first_arm_per_pool(rows))):
        print(f"\n== {title} ==")
        for n, f in sets.items():
            print(line(n, [r for r in data if f(r)]))
    print("\n== po kubełku płynności x dzień (suma $, N) ==")
    import datetime
    by = defaultdict(list)
    for r in rows:
        day = datetime.datetime.fromtimestamp(r["entry_ts"], datetime.timezone.utc)
        by[(day.strftime("%m-%d"), r["liqb"])].append(r)
    for k in sorted(by):
        s = stats(by[k]); print(k, s["n"], round(s["sum"]), round(s["e"], 2))


if __name__ == "__main__":
    main(sys.argv[1])
