"""Unit tests for the pure comparison service (no app, no DB)."""

from decimal import Decimal

import pytest

from app.services.comparison import (
    ComparisonConfig,
    DeltaLevel,
    LowRule,
    OfferInput,
    Status,
    compare,
    gross,
)

VAT = Decimal("19")
R, N, P = Status.RECEIVED, Status.NO_OFFER, Status.PENDING


def offers(*specs):
    """offers(("A", 100), ("B", None, N), ("C", None, P)) -> list[OfferInput]"""
    result = []
    for i, spec in enumerate(specs, start=1):
        name, price, *status = spec
        result.append(OfferInput(i, name, status[0] if status else R, price))
    return result


def by_name(result):
    return {r.supplier_name: r for r in result.rows}


# --- gross ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("net", "vat", "expected"),
    [
        (10_000, "19", 11_900),
        (10_000, "7", 10_700),
        (10_000, "0", 10_000),
        (1, "19", 1),        # 1.19 -> 1
        (3, "19", 4),        # 3.57 -> 4
        (50, "19", 60),      # 59.5 -> 60 (half up)
        (150, "7", 161),     # 160.5 -> 161 (half up, not banker's rounding)
        (12345, "7.5", 13271),  # 13270.875 -> 13271
    ],
)
def test_gross(net, vat, expected):
    assert gross(net, Decimal(vat)) == expected


# --- ranking ---------------------------------------------------------------------------


def test_ranks_received_offers_by_price():
    res = compare(100_000, VAT, offers(("C", 90_000), ("A", 70_000), ("B", 80_000)))
    assert [(r.supplier_name, r.rank) for r in res.rows] == [("A", 1), ("B", 2), ("C", 3)]


def test_tied_prices_share_rank_and_are_all_best():
    res = compare(100_000, VAT, offers(("B", 70_000), ("A", 70_000), ("C", 80_000)))
    assert [(r.supplier_name, r.rank, r.is_best) for r in res.rows] == [
        ("A", 1, True), ("B", 1, True), ("C", 3, False),
    ]
    assert [r.supplier_name for r in res.best_rows] == ["A", "B"]


def test_tie_in_the_middle():
    res = compare(0, VAT, offers(("A", 1), ("B", 2), ("C", 2), ("D", 3)))
    assert [r.rank for r in res.rows] == [1, 2, 2, 4]


def test_pending_and_no_offer_are_unranked_and_at_the_bottom():
    res = compare(100_000, VAT, offers(
        ("Zeta", None, P), ("Beta", None, N), ("Alpha", 90_000), ("Ypsilon", None, P), ("Gamma", None, N),
    ))
    assert [(r.supplier_name, r.status, r.rank) for r in res.rows] == [
        ("Alpha", R, 1), ("Beta", N, None), ("Gamma", N, None), ("Ypsilon", P, None), ("Zeta", P, None),
    ]
    for r in res.rows[1:]:
        assert r.net_cents is None and r.gross_cents is None and not r.is_best and not r.unusually_low


def test_no_offer_price_is_ignored():
    res = compare(100_000, VAT, offers(("A", 50, N), ("B", 90_000)))
    assert res.best_cents == 90_000
    assert by_name(res)["A"].net_cents is None


def test_received_without_price_is_an_error():
    with pytest.raises(ValueError):
        compare(100, VAT, offers(("A", None)))


def test_negative_price_is_an_error():
    with pytest.raises(ValueError):
        compare(100, VAT, offers(("A", -1)))


# --- deltas -----------------------------------------------------------------------------


def test_gross_and_deltas():
    res = compare(100_000, VAT, offers(("A", 90_000), ("B", 108_000)))
    a, b = by_name(res)["A"], by_name(res)["B"]
    assert (a.gross_cents, b.gross_cents) == (107_100, 128_520)
    assert (a.delta_estimate_cents, a.delta_estimate_pct) == (-10_000, Decimal(-10))
    assert (b.delta_estimate_cents, b.delta_estimate_pct) == (8_000, Decimal(8))
    assert a.delta_best_pct == 0
    assert b.delta_best_pct == Decimal(20)


@pytest.mark.parametrize(
    ("price", "level"),
    [
        (90_000, DeltaLevel.GREEN),   # -10 %
        (100_000, DeltaLevel.GREEN),  # 0 % (green includes 0)
        (100_001, DeltaLevel.YELLOW), # +0.001 %
        (110_000, DeltaLevel.YELLOW), # +10 % (yellow includes the limit)
        (110_001, DeltaLevel.RED),    # just above +10 %
    ],
)
def test_delta_estimate_levels(price, level):
    (row,) = compare(100_000, VAT, offers(("A", price))).rows
    assert row.delta_estimate_level == level


def test_delta_levels_follow_config():
    cfg = ComparisonConfig(delta_green_max_pct=Decimal(5), delta_yellow_max_pct=Decimal(15))
    res = compare(100_000, VAT, offers(("A", 104_000), ("B", 112_000), ("C", 116_000)), cfg)
    assert [r.delta_estimate_level for r in res.rows] == [DeltaLevel.GREEN, DeltaLevel.YELLOW, DeltaLevel.RED]


@pytest.mark.parametrize("estimate", [0, None])
def test_no_estimate_means_no_estimate_percentages(estimate):
    res = compare(estimate, VAT, offers(("A", 50_000), ("B", 60_000)))
    for r in res.rows:
        assert r.delta_estimate_pct is None
        assert r.delta_estimate_level is None
        assert all(reason.rule != LowRule.ESTIMATE for reason in r.low_reasons)
    assert res.savings_cents is None and res.savings_pct is None
    assert by_name(res)["B"].delta_best_pct == Decimal(20)  # still compared with the best


def test_estimate_zero_still_has_gross_and_absolute_delta_is_none():
    res = compare(0, VAT, offers(("A", 100)))
    assert res.estimate_gross_cents == 0
    assert res.rows[0].delta_estimate_cents is None


def test_best_price_zero():
    res = compare(100_000, VAT, offers(("A", 0), ("B", 0), ("C", 500)))
    a, c = by_name(res)["A"], by_name(res)["C"]
    assert a.is_best and by_name(res)["B"].is_best
    assert a.delta_best_pct == 0
    assert c.delta_best_pct is None  # no percentage relative to 0


# --- unusually low ------------------------------------------------------------------------


def test_low_vs_next_offer_at_threshold():
    # 80.000 is exactly 20 % below 100.000 -> flagged (rule is >=)
    res = compare(None, VAT, offers(("A", 80_000), ("B", 100_000)))
    (reason,) = by_name(res)["A"].low_reasons
    assert reason.rule == LowRule.NEXT_OFFER
    assert reason.pct_below == Decimal(20)
    assert reason.reference_cents == 100_000
    assert not by_name(res)["B"].unusually_low


def test_low_vs_next_offer_just_below_threshold():
    res = compare(None, VAT, offers(("A", 80_001), ("B", 100_000)))
    assert not by_name(res)["A"].unusually_low


def test_low_vs_next_needs_two_offers():
    # Only one received offer: the next-offer rule does not apply.
    res = compare(None, VAT, offers(("A", 1), ("B", None, N), ("C", None, P)))
    assert not res.rows[0].unusually_low


def test_low_vs_next_compares_with_next_higher_price_not_a_tie():
    # A and B tie at 50.000; the next higher price is 100.000, so both are 50 % below it.
    res = compare(None, VAT, offers(("A", 50_000), ("B", 50_000), ("C", 100_000)))
    for name in "AB":
        (reason,) = by_name(res)[name].low_reasons
        assert reason.reference_cents == 100_000
        assert reason.pct_below == Decimal(50)


def test_all_tied_is_not_low():
    res = compare(None, VAT, offers(("A", 50_000), ("B", 50_000)))
    assert not any(r.unusually_low for r in res.rows)


def test_low_vs_next_applies_to_every_offer_with_a_higher_one():
    # B is 25 % below C even though B is not the cheapest.
    res = compare(None, VAT, offers(("A", 70_000), ("B", 75_000), ("C", 100_000)))
    assert not by_name(res)["A"].unusually_low  # 6.7 % below B
    assert [r.rule for r in by_name(res)["B"].low_reasons] == [LowRule.NEXT_OFFER]


def test_low_vs_estimate():
    res = compare(100_000, VAT, offers(("A", 80_000)))
    (reason,) = res.rows[0].low_reasons
    assert reason.rule == LowRule.ESTIMATE
    assert reason.pct_below == Decimal(20)
    assert reason.reference_cents == 100_000


def test_low_vs_estimate_just_below_threshold():
    res = compare(100_000, VAT, offers(("A", 80_001)))
    assert not res.rows[0].unusually_low


def test_both_rules():
    res = compare(100_000, VAT, offers(("A", 50_000), ("B", 90_000)))
    assert [r.rule for r in by_name(res)["A"].low_reasons] == [LowRule.NEXT_OFFER, LowRule.ESTIMATE]


def test_thresholds_follow_config():
    cfg = ComparisonConfig(low_vs_next_pct=Decimal(10), low_vs_estimate_pct=Decimal(30))
    res = compare(100_000, VAT, offers(("A", 75_000), ("B", 85_000)), cfg)
    # 11.8 % below B -> flagged (>= 10); 25 % below estimate -> not flagged (< 30)
    assert [r.rule for r in by_name(res)["A"].low_reasons] == [LowRule.NEXT_OFFER]


def test_config_from_mapping():
    cfg = ComparisonConfig.from_mapping({
        "UNUSUALLY_LOW_VS_NEXT_PCT": 15, "UNUSUALLY_LOW_VS_ESTIMATE_PCT": 25.5,
        "DELTA_GREEN_MAX_PCT": 0, "DELTA_YELLOW_MAX_PCT": 10,
    })
    assert cfg.low_vs_next_pct == Decimal(15)
    assert cfg.low_vs_estimate_pct == Decimal("25.5")


# --- summary --------------------------------------------------------------------------------


def test_summary():
    res = compare(100_000, VAT, offers(
        ("A", 85_000), ("B", 95_000), ("C", None, N), ("D", None, P), ("E", 99_000),
    ))
    assert (res.count_received, res.count_no_offer, res.count_pending) == (3, 1, 1)
    assert res.estimate_gross_cents == 119_000
    assert (res.best_cents, res.best_gross_cents) == (85_000, 101_150)
    assert (res.savings_cents, res.savings_pct) == (15_000, Decimal(15))
    assert res.has_offers


def test_negative_savings_when_best_is_above_estimate():
    res = compare(100_000, VAT, offers(("A", 120_000)))
    assert (res.savings_cents, res.savings_pct) == (-20_000, Decimal(-20))


def test_no_offers_at_all():
    res = compare(100_000, VAT, [])
    assert res.rows == ()
    assert res.best_cents is None and res.best_gross_cents is None and res.savings_cents is None
    assert not res.has_offers


def test_only_pending():
    res = compare(100_000, VAT, offers(("A", None, P)))
    assert not res.has_offers
    assert res.count_pending == 1
    assert res.best_rows == ()


def test_exact_percentages_are_not_rounded():
    res = compare(30_000, VAT, offers(("A", 10_000), ("B", 20_000)))
    pct = by_name(res)["A"].delta_estimate_pct
    assert pct == (Decimal(10_000) - 30_000) / 30_000 * 100  # -66.666…, rounding is the view's job


def test_service_has_no_flask_or_db_imports():
    """CLAUDE.md rule: the comparison logic is a pure function."""
    import ast
    import pathlib

    import app.services.comparison as mod

    tree = ast.parse(pathlib.Path(mod.__file__).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0] if node.level == 0 else "<relative>")
    assert imported <= {"collections", "dataclasses", "decimal", "enum"}, imported


def test_award_total_counts_awarded_lots_only():
    from app.services.comparison import ComparisonConfig, award_total

    t = award_total([(100_00, 90_00), (50_00, None), (30_00, 33_00)], ComparisonConfig())
    assert (t.estimate_cents, t.lots_awarded, t.awarded_cents, t.awarded_estimate_cents) == (180_00, 2, 123_00, 130_00)
    assert t.delta_cents == -7_00 and not t.complete
    empty = award_total([(100_00, None)], ComparisonConfig())
    assert empty.delta_cents is None and empty.delta_pct is None
