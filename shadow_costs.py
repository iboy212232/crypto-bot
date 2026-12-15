"""Read-only network samples and integer-lamport accounting for SHADOW."""
import math
import os
import time

import requests


class FeeSampler:
    """One sampler per worker. Do not retain or log provider errors or URLs."""
    def __init__(self, now=time.monotonic):
        self.now = now
        self.cache = {}

    def fetch(self, method, params):
        response = requests.post(os.getenv("SOLANA_RPC") or "https://api.mainnet-beta.solana.com",
                                 json=dict(jsonrpc="2.0", id=1, method=method, params=params),
                                 timeout=2)
        response.raise_for_status()
        return response.json()["result"]

    def sample(self, key, ttl, read):
        now = self.now()
        if key not in self.cache or self.cache[key][0] <= now:
            try:
                value = read()
            except (requests.RequestException, ValueError, KeyError, TypeError, IndexError, OverflowError):
                value = None
                ttl = 20
            self.cache[key] = (now + ttl, value)
        return self.cache[key][1]

    def priority(self):
        def read():
            rows = self.fetch("getRecentPrioritizationFees", [])
            prices = sorted(nonnegative(r["prioritizationFee"]) for r in rows)
            return prices[math.ceil(.75 * len(prices)) - 1]
        return self.sample("priority", 30, read)

    def rent(self):
        def read():
            value = nonnegative(self.fetch("getMinimumBalanceForRentExemption", [165]))
            if not value:
                raise ValueError("Brak wartości depozytu")
            return value
        return self.sample("rent", 3600, read)


def nonnegative(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not 0 <= value <= 2**53 or int(value) != value:
        raise ValueError("Niepoprawna wartość opłaty")
    return int(value)


def side(q, cfg, sampler, opening=False):
    base = nonnegative(q.get("signature_fee_lamports") or 0) or 5000
    priority = nonnegative(q.get("prioritization_fee_lamports") or 0)
    source = "Jupiter"
    if not priority:
        price = sampler.priority() if sampler else None
        if price is None:
            source = "stała"
            priority = max(0, cfg["fee"] - base)
        else:
            source = "RPC"
            priority = (price * cfg["cu"] + 999999) // 1000000
    # One fresh ATA per position, closed after the entire simulated sale.
    rent = 0
    if opening and cfg["ata"]:
        rent = nonnegative(q.get("rent_fee_lamports") or 0) or (sampler.rent() if sampler else None)
        if not rent:
            raise ValueError("Brak depozytu ATA")
    return dict(base=base, priority=priority, source=source, rent=rent, tip=cfg["tip"],
                route_bps=q.get("fee_bps"), total=base+priority+cfg["tip"])


def exit_costs(pos, quote, sampler):
    cfg = pos["cfg"]
    raw = int(quote["out_amount_raw"])
    net_tokens = raw * (10000 - cfg["slip_bps"]) // 10000
    if "buy" not in pos:  # Existing positions keep their original fee model.
        return net_tokens - cfg["fee"], None
    buy = pos["buy"]
    sell = side(quote, cfg, sampler)
    # Approximate the no-slippage exit by scaling the executable quote.
    # Route costs and impact are already in the quote; don't subtract feeBps again.
    gross_out = raw * pos["quoted_qty"] // pos["qty"]
    slip = gross_out - net_tokens
    network = buy["base"] + sell["base"]
    priority = buy["priority"] + sell["priority"]
    close = cfg["close_fee"] if buy["rent"] else 0
    failed = cfg["failed"] * (sell["base"] + sell["priority"])
    proceeds = net_tokens - sell["total"] - close - failed
    costs = dict(gross=gross_out - cfg["amount"], slip=slip, base=network,
                 priority=priority, close=close, failed=failed, tips=buy["tip"]+sell["tip"],
                 total=slip+buy["total"]+sell["total"]+close+failed,
                 locked=buy["rent"], buy_source=buy["source"], sell_source=sell["source"],
                 buy_bps=buy["route_bps"], sell_bps=sell["route_bps"])
    return proceeds, costs
