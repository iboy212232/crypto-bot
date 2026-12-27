"""Additional tests: pump×liquidity, liq-collapse per bucket, a tighter stop scenario, size vs result."""
import random
import sys
from collections import defaultdict

from strategy_backtest import ci, feats, line, stats
from strategy_data import load_dataset

SL = {"momentum_fast": 10, "momentum_slow": 12, "dip_after_pump": 10, "buy_flow": 10}


def diff_ci(a, b, iters=2000):
    """CI of the difference of means (a-b), bootstrap by pool (disjoint pools -> separate sampling)."""
    def pools(rows):
        g = defaultdict(list)
        for r in rows:
            g[r["pool"]].append(r["pnl_usd"])
        return list(g.values())
    if not a or not b:
        return (float("nan"),) * 2
    ga, gb = pools(a), pools(b)
    rnd = random.Random(2)
    out = []
    for _ in range(iters):
        sa = [x for _ in ga for x in rnd.choice(ga)]
        sb = [x for _ in gb for x in rnd.choice(gb)]
        out.append(sum(sa) / len(sa) - sum(sb) / len(sb))
    out.sort()
    return out[int(.025 * iters)], out[int(.975 * iters)]


def main(d):
    rows = [feats(r) for r in load_dataset(d)]
    print("== liq-collapse / pnl<-50% by liquidity ==")
    for b in ("<10k", "10-30k", "30-100k", "100k+"):
        s = [r for r in rows if r["liqb"] == b]
        if not s:
            print(f"{b:8s} N=0")
            continue
        print(f"{b:8s} N={len(s):4d} collapse={sum(r['reason']=='liq-collapse' for r in s)/len(s)*100:4.1f}% "
              f"stop={sum(r['reason']=='stop' for r in s)/len(s)*100:4.1f}% pump={sum(r['pump'] for r in s)/len(s)*100:3.0f}%")
    print("\n== pump x liquidity ==")
    for b in ("<10k", "10-30k", "30k+"):
        for p in (True, False):
            s = [r for r in rows if (r["liqb"] in ("30-100k", "100k+") if b == "30k+" else r["liqb"] == b) and r["pump"] == p]
            print(line(f"{b} pump={p}", s))
    pu, npu = [r for r in rows if r["pump"]], [r for r in rows if not r["pump"]]
    print("difference E pump-nonpump:", round(stats(pu)["e"] - stats(npu)["e"], 2), "CI", [round(x, 2) for x in diff_ci(pu, npu)])
    cut = int(len(rows) * .6)
    for nm, part in (("train", rows[:cut]), ("test", rows[cut:])):
        a, b = [r for r in part if r["pump"]], [r for r in part if not r["pump"]]
        print(nm, "difference", round(stats(a)["e"] - stats(b)["e"], 2), "CI", [round(x, 2) for x in diff_ci(a, b)])
    print("\n== composite rules (selected on train, evaluated on test) ==")
    rules = {"liq>=10k": lambda r: r["liqb"] in ("10-30k", "30-100k", "100k+"),
             "liq>=10k & pump": lambda r: r["liqb"] in ("10-30k", "30-100k", "100k+") and r["pump"],
             "liq>=30k": lambda r: r["liqb"] in ("30-100k", "100k+"),
             "pump": lambda r: r["pump"]}
    for n, f in rules.items():
        print(line(n + " [train]", [r for r in rows[:cut] if f(r)]))
        print(line(n + " [test]", [r for r in rows[cut:] if f(r)]))
    print("\n== scenario: the stop hits close to SL (a 2 s tick instead of ~66 s) – UPPER BOUND ==")
    base = stats(rows)
    adj = []
    for r in rows:
        r2 = dict(r)
        if r["reason"] == "stop":
            cap = -(SL[r["arm"]] + 3.0)  # SL + fee 2x0.5% + slippage ~2% (shallow pools)
            if r["pnl_pct"] < cap:
                r2["pnl_pct"] = cap
                r2["pnl_usd"] = r["size"] * cap / 100
        adj.append(r2)
    print(line("current", rows)); print(line("stop clipped to SL+3pp", adj))
    print(line("  + liq>=10k", [r for r in adj if r["liqb"] in ("10-30k", "30-100k", "100k+")]))
    print(line("  + liq>=30k", [r for r in adj if r["liqb"] in ("30-100k", "100k+")]))
    print("\n== size vs result % ==")
    for lo, hi in ((0, 12), (12, 18), (18, 21), (21, 100)):
        s = [r for r in rows if lo <= r["size"] < hi]
        if not s:
            print(f"size {lo}-{hi}: N=0")
            continue
        print(f"size {lo}-{hi}: N={len(s)} avg pnl% {sum(r['pnl_pct'] for r in s)/len(s):+.2f}")
    print("\n== only data after 12-04 (ai_asks, exact liquidity) ==")
    ex = [r for r in rows if r["liq"]]
    for lo, hi in ((0, 5e3), (5e3, 10e3), (10e3, 20e3), (20e3, 30e3), (30e3, 1e9)):
        print(line(f"liq {lo/1e3:.0f}-{hi/1e3:.0f}k", [r for r in ex if lo <= r["liq"] < hi]))
    for lo, hi in ((0, 5), (5, 10), (10, 30), (30, 1e9)):
        print(line(f"age {lo}-{hi}m", [r for r in ex if r["age"] is not None and lo <= r["age"] < hi]))


if __name__ == "__main__":
    main(sys.argv[1])
