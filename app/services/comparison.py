"""Offer comparison: ranking, gross prices, deltas and the "unusually low" flag.

A pure function with no Flask or DB imports. Views build `OfferInput`s, call
`compare()` and only display the result. All money is integer cents, net.
Percentages are exact `Decimal`s; rounding is left to the display.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

HUNDRED = Decimal(100)


class Status(StrEnum):
    RECEIVED = "received"
    NO_OFFER = "no_offer"
    PENDING = "pending"  # the supplier has no Offer row


class DeltaLevel(StrEnum):
    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"


class LowRule(StrEnum):
    NEXT_OFFER = "next_offer"  # far below the next higher offer
    ESTIMATE = "estimate"  # far below the cost estimate


@dataclass(frozen=True)
class OfferInput:
    supplier_id: int
    supplier_name: str
    status: Status
    price_cents: int | None = None  # net; required if status is RECEIVED, else ignored


@dataclass(frozen=True)
class ComparisonConfig:
    low_vs_next_pct: Decimal = Decimal(20)
    low_vs_estimate_pct: Decimal = Decimal(20)
    delta_green_max_pct: Decimal = Decimal(0)
    delta_yellow_max_pct: Decimal = Decimal(10)

    @classmethod
    def from_mapping(cls, config: Mapping) -> "ComparisonConfig":
        """Build from a Flask-style config mapping (see default_config.py)."""
        return cls(
            low_vs_next_pct=Decimal(str(config["UNUSUALLY_LOW_VS_NEXT_PCT"])),
            low_vs_estimate_pct=Decimal(str(config["UNUSUALLY_LOW_VS_ESTIMATE_PCT"])),
            delta_green_max_pct=Decimal(str(config["DELTA_GREEN_MAX_PCT"])),
            delta_yellow_max_pct=Decimal(str(config["DELTA_YELLOW_MAX_PCT"])),
        )


@dataclass(frozen=True)
class LowReason:
    rule: LowRule
    pct_below: Decimal  # how far below the reference, in percent
    reference_cents: int  # the next higher offer, or the estimate


@dataclass(frozen=True)
class ComparisonRow:
    supplier_id: int
    supplier_name: str
    status: Status
    rank: int | None = None  # only received offers; ties share a rank (1, 1, 3)
    net_cents: int | None = None
    gross_cents: int | None = None
    delta_estimate_cents: int | None = None  # net - estimate
    delta_estimate_pct: Decimal | None = None  # None without a positive estimate
    delta_estimate_level: DeltaLevel | None = None
    delta_best_pct: Decimal | None = None
    is_best: bool = False
    low_reasons: tuple[LowReason, ...] = ()

    @property
    def unusually_low(self) -> bool:
        return bool(self.low_reasons)


@dataclass(frozen=True)
class ComparisonResult:
    rows: tuple[ComparisonRow, ...]  # received by rank, then no offer, then pending
    estimate_cents: int | None
    estimate_gross_cents: int | None
    best_cents: int | None
    best_gross_cents: int | None
    savings_cents: int | None  # estimate - best; negative if the best offer is above the estimate
    savings_pct: Decimal | None
    count_received: int
    count_no_offer: int
    count_pending: int
    best_rows: tuple[ComparisonRow, ...] = field(default=())

    @property
    def has_offers(self) -> bool:
        return self.count_received > 0


@dataclass(frozen=True)
class AwardTotal:
    """The procurement as a whole: total estimate against the awarded prices.

    The delta compares the awarded prices with the estimates of the awarded lots only, so a
    partly awarded procurement is not shown as a saving because lots are still open."""

    estimate_cents: int  # all lots
    lot_count: int
    lots_awarded: int
    awarded_cents: int  # sum of the awarded offers (net)
    awarded_estimate_cents: int  # estimates of the awarded lots
    delta_cents: int | None  # awarded - awarded_estimate; None before any award
    delta_pct: Decimal | None
    delta_level: DeltaLevel | None

    @property
    def complete(self) -> bool:
        return self.lots_awarded == self.lot_count


def award_total(lots: list[tuple[int, int | None]], cfg: ComparisonConfig) -> AwardTotal:
    """lots: (estimate_cents, awarded net price or None) per lot."""
    awarded = [(est, price) for est, price in lots if price is not None]
    awarded_cents = sum(p for _, p in awarded)
    awarded_estimate = sum(e for e, _ in awarded)
    pct = _pct_change(awarded_cents, awarded_estimate) if awarded else None
    return AwardTotal(
        estimate_cents=sum(e for e, _ in lots),
        lot_count=len(lots),
        lots_awarded=len(awarded),
        awarded_cents=awarded_cents,
        awarded_estimate_cents=awarded_estimate,
        delta_cents=awarded_cents - awarded_estimate if awarded else None,
        delta_pct=pct,
        delta_level=_level(pct, cfg),
    )


def gross(net_cents: int, vat_rate: Decimal) -> int:
    """Net cents plus VAT, rounded half up to whole cents."""
    return int((Decimal(net_cents) * (HUNDRED + vat_rate) / HUNDRED).to_integral_value(ROUND_HALF_UP))


def _pct_change(value: int, reference: int) -> Decimal | None:
    """(value - reference) / reference in percent; None if the reference is not positive."""
    if reference <= 0:
        return None
    return (Decimal(value) - reference) / reference * HUNDRED


def _level(pct: Decimal | None, cfg: ComparisonConfig) -> DeltaLevel | None:
    if pct is None:
        return None
    if pct <= cfg.delta_green_max_pct:
        return DeltaLevel.GREEN
    if pct <= cfg.delta_yellow_max_pct:
        return DeltaLevel.YELLOW
    return DeltaLevel.RED


def compare(
    estimate_cents: int | None,
    vat_rate: Decimal,
    offers: list[OfferInput],
    cfg: ComparisonConfig | None = None,
) -> ComparisonResult:
    cfg = cfg or ComparisonConfig()
    vat_rate = Decimal(vat_rate)
    estimate = estimate_cents if estimate_cents and estimate_cents > 0 else None

    received = [o for o in offers if o.status == Status.RECEIVED]
    for o in received:
        if o.price_cents is None or o.price_cents < 0:
            raise ValueError(f"Received offer of supplier {o.supplier_id} needs a price >= 0")
    received.sort(key=lambda o: (o.price_cents, o.supplier_name.casefold(), o.supplier_id))

    prices = [o.price_cents for o in received]
    best = prices[0] if prices else None
    distinct_prices = sorted(set(prices))

    rows: list[ComparisonRow] = []
    for o in received:
        price = o.price_cents
        rank = prices.index(price) + 1  # competition ranking: ties share the lowest rank

        reasons: list[LowReason] = []
        if len(received) >= 2:
            higher = [p for p in distinct_prices if p > price]
            if higher:
                nxt = higher[0]
                below = (Decimal(nxt) - price) / nxt * HUNDRED
                if below >= cfg.low_vs_next_pct:
                    reasons.append(LowReason(LowRule.NEXT_OFFER, below, nxt))
        if estimate is not None:
            below = (Decimal(estimate) - price) / estimate * HUNDRED
            if below >= cfg.low_vs_estimate_pct:
                reasons.append(LowReason(LowRule.ESTIMATE, below, estimate))

        delta_pct = _pct_change(price, estimate) if estimate is not None else None
        if best == 0:
            delta_best = Decimal(0) if price == 0 else None
        else:
            delta_best = _pct_change(price, best)

        rows.append(
            ComparisonRow(
                supplier_id=o.supplier_id,
                supplier_name=o.supplier_name,
                status=Status.RECEIVED,
                rank=rank,
                net_cents=price,
                gross_cents=gross(price, vat_rate),
                delta_estimate_cents=price - estimate if estimate is not None else None,
                delta_estimate_pct=delta_pct,
                delta_estimate_level=_level(delta_pct, cfg),
                delta_best_pct=delta_best,
                is_best=price == best,
                low_reasons=tuple(reasons),
            )
        )

    for status in (Status.NO_OFFER, Status.PENDING):
        others = sorted(
            (o for o in offers if o.status == status),
            key=lambda o: (o.supplier_name.casefold(), o.supplier_id),
        )
        rows.extend(ComparisonRow(o.supplier_id, o.supplier_name, status) for o in others)

    savings_cents = estimate - best if estimate is not None and best is not None else None
    return ComparisonResult(
        rows=tuple(rows),
        estimate_cents=estimate_cents,
        estimate_gross_cents=gross(estimate_cents, vat_rate) if estimate_cents is not None else None,
        best_cents=best,
        best_gross_cents=gross(best, vat_rate) if best is not None else None,
        savings_cents=savings_cents,
        savings_pct=Decimal(savings_cents) / estimate * HUNDRED if savings_cents is not None else None,
        count_received=len(received),
        count_no_offer=sum(1 for o in offers if o.status == Status.NO_OFFER),
        count_pending=sum(1 for o in offers if o.status == Status.PENDING),
        best_rows=tuple(r for r in rows if r.is_best),
    )
