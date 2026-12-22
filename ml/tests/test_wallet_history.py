from ml.wallet_history import positions, samples


def trade(ts, side="buy", amount=1, cost=1, quote="SOL"):
    return dict(ts=ts, side=side, amount=amount, cost=cost, quote=quote)


def test_partial_sales_and_reentry():
    a, b = positions([trade(1, amount=2), trade(3, "sell"), trade(5, "sell"), trade(6)])
    assert (a["gross"], a["first_sale_s"], a["end"]) == (1, 2, 5)
    assert b["status"] == "unclosed" and "gross" not in b


def test_incomplete_or_ambiguous():
    for rows, reason in [
        ([trade(1, "sell")], "unknown_inventory"),
        ([trade(1), trade(2, "sell", 2)], "oversold"),
        ([trade(1), trade(1, "sell")], "ambiguous_second"),
        ([trade(1), trade(2, "sell", quote="USDC")], "mixed_quote"),
    ]:
        result, = positions(rows)
        assert result["status"] == reason and "gross" not in result


def test_asof_features_and_censored_edge():
    groups = {("a", "m"): [trade(1), trade(61, "sell")],
              ("b", "m"): [trade(1)], ("a", "n"): [trade(61)],
              ("a", "p"): [trade(62)], ("c", "m"): [trade(63)]}
    a, b, c, d = samples(groups, 122)
    assert a["fast"] == 1 and b["earlier_wallets"] == 0
    assert c["prior"] == 0 and d["prior"] == 1 and d["rate"] == 2/3
