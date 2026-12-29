"""Queries and rules for procurements shared by the web pages and the API.

No request or template code here: callers pass in filters, the user and the config.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import Select, func, select
from sqlalchemy.orm import joinedload, selectinload

from ..extensions import db
from ..models import Offer, Procurement, Supplier
from .comparison import ComparisonConfig, ComparisonResult, OfferInput, Status, compare

# List filters. The defaults show what still needs work.
AWARD_FILTERS = ("open", "awarded", "all")  # open = no award yet
OFFER_FILTERS = ("any", "none", "partial")  # none = no offer received; partial = some, others pending


@dataclass(frozen=True)
class ListFilters:
    award: str = "open"
    offers: str = "any"
    mine: bool = False
    q: str = ""  # substring of reference no. or title, case-insensitive (API only for now)

    @classmethod
    def parse(cls, award: str | None, offers: str | None, mine: bool) -> "ListFilters":
        """Unknown values fall back to the defaults (as on the web list)."""
        return cls(
            award=award if award in AWARD_FILTERS else "open",
            offers=offers if offers in OFFER_FILTERS else "any",
            mine=mine,
        )

    @property
    def is_default(self) -> bool:
        return self == ListFilters()


def list_query(filters: ListFilters, user_id: int | None) -> Select:
    """Rows of (Procurement, supplier_count, offer_count, best_price_cents), newest first."""
    supplier_count = (
        select(func.count(Supplier.id)).where(Supplier.procurement_id == Procurement.id).scalar_subquery()
    )
    offer_count = (
        select(func.count(Offer.id))
        .join(Supplier)
        .where(Supplier.procurement_id == Procurement.id, Offer.status == Offer.STATUS_RECEIVED)
        .scalar_subquery()
    )
    # A supplier without an Offer row is pending.
    pending_count = (
        select(func.count(Supplier.id))
        .outerjoin(Offer)
        .where(Supplier.procurement_id == Procurement.id, Offer.id.is_(None))
        .scalar_subquery()
    )
    # Display only: the lowest received net price. Ranking and flags live in comparison.py.
    best_price = (
        select(func.min(Offer.price_cents))
        .join(Supplier)
        .where(Supplier.procurement_id == Procurement.id, Offer.status == Offer.STATUS_RECEIVED)
        .scalar_subquery()
    )
    query = (
        select(
            Procurement,
            supplier_count.label("supplier_count"),
            offer_count.label("offer_count"),
            best_price.label("best_price_cents"),
        )
        .options(joinedload(Procurement.created_by), joinedload(Procurement.awarded_supplier))
        .order_by(Procurement.created_at.desc(), Procurement.id.desc())
    )
    if filters.award == "open":
        query = query.where(Procurement.awarded_supplier_id.is_(None))
    elif filters.award == "awarded":
        query = query.where(Procurement.awarded_supplier_id.is_not(None))
    if filters.offers == "none":
        query = query.where(offer_count == 0)
    elif filters.offers == "partial":
        query = query.where(offer_count > 0, pending_count > 0)
    if filters.q:
        pattern = "%" + filters.q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(
            func.lower(Procurement.reference_no).like(pattern, escape="\\")
            | func.lower(Procurement.title).like(pattern, escape="\\")
        )
    if filters.mine:
        query = query.where(Procurement.created_by_id == user_id)
    return query


def suppliers_of(procurement_id: int) -> list[Supplier]:
    """The procurement's suppliers with their offers, by name (case-insensitive)."""
    return list(
        db.session.scalars(
            select(Supplier)
            .where(Supplier.procurement_id == procurement_id)
            .options(selectinload(Supplier.offer), selectinload(Supplier.company))
            .order_by(func.lower(Supplier.name))
        )
    )


def offer_status(supplier: Supplier) -> Status:
    return Status(supplier.offer.status) if supplier.offer else Status.PENDING


def compare_procurement(
    procurement: Procurement, suppliers: list[Supplier], config: Mapping
) -> ComparisonResult:
    offers = [
        OfferInput(s.id, s.name, offer_status(s), s.offer.price_cents if s.offer else None) for s in suppliers
    ]
    return compare(
        procurement.cost_estimate_cents, procurement.vat_rate, offers, ComparisonConfig.from_mapping(config)
    )


class AwardHint(StrEnum):
    NOT_LOWEST = "not_lowest"
    UNUSUALLY_LOW = "unusually_low"


def award_hint_codes(result: ComparisonResult, supplier_id: int | None) -> list[AwardHint]:
    """Warnings about awarding to this supplier. They make a reason required, nothing more."""
    row = next((r for r in result.rows if r.supplier_id == supplier_id), None)
    if row is None:
        return []
    hints = []
    if not row.is_best:
        hints.append(AwardHint.NOT_LOWEST)
    if row.unusually_low:
        hints.append(AwardHint.UNUSUALLY_LOW)
    return hints
