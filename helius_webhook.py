"""Copy-trading signals from a Helius `raw` webhook."""

from decimal import Decimal


def signature(tx: dict) -> str | None:
    try:
        return tx["transaction"]["signatures"][0] or None
    except (KeyError, IndexError, TypeError):
        return None


def _holdings(balances: list, owner: str) -> list[dict]:
    totals = {}  # mint -> [raw amount, ui amount, decimals]
    for row in balances:
        if row.get("owner") != owner:
            continue
        token = row["uiTokenAmount"]
        total = totals.setdefault(row["mint"], [0, Decimal(0), token["decimals"]])
        total[0] += int(token["amount"])
        total[1] += Decimal(token["uiAmountString"])
    # An emptied account that stays open is not a holding.
    return [{"mint": mint, "amount": str(raw), "ui_amount": format(ui, "f"), "decimals": decimals}
            for mint, (raw, ui, decimals) in sorted(totals.items()) if raw]


def snapshots(tx: dict, watched: set[str]) -> list[tuple[dict, dict]]:
    """(previous, current) for each watched owner whose token state changed; [] on bad input."""
    try:
        meta, block_time = tx["meta"], tx["blockTime"]
        if meta.get("err") is not None or block_time is None:
            return []
        pre, post = meta["preTokenBalances"], meta["postTokenBalances"]
        owners = {row.get("owner") for row in pre + post} & watched
        pairs = []
        for owner in sorted(owners):
            before, after = _holdings(pre, owner), _holdings(post, owner)
            if before == after:
                continue
            base = {"address": owner, "timestamp": block_time, "provider": "helius_webhook",
                    "data_quality": "ok", "finality_status": "confirmed"}
            pairs.append(({**base, "holdings": before},
                          {**base, "holdings": after, "latest_signature": signature(tx),
                           "latest_slot": tx.get("slot"), "block_time": block_time}))
        return pairs
    except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
        return []
