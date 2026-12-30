"""Queries and rules for procurements shared by the web pages and the API.

No request or template code here: callers pass in filters, the user and the config.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from flask_babel import lazy_gettext as _l
from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload

from ..extensions import db
from ..models import Offer, Procurement, Supplier, procurement_product_line
from . import product_lines as product_line_service
from . import reference
from .comparison import ComparisonConfig, ComparisonResult, OfferInput, Status, compare
from .errors import ValidationFailed, add_error, raise_if

# List filters. The defaults show what still needs work.
AWARD_FILTERS = ("open", "awarded", "all")  # open = no award yet
OFFER_FILTERS = ("any", "none", "partial")  # none = no offer received; partial = some, others pending


@dataclass(frozen=True)
class ListFilters:
    award: str = "open"
    offers: str = "any"
    mine: bool = False
    q: str = ""  # substring of reference no. or title, case-insensitive (API only for now)
    product_line: int | str | None = None  # None = all, "none" = without product line, or an ID

    @classmethod
    def parse(cls, award: str | None, offers: str | None, mine: bool,
              product_line: str | None = None) -> "ListFilters":
        """Unknown values fall back to the defaults (as on the web list)."""
        return cls(
            award=award if award in AWARD_FILTERS else "open",
            offers=offers if offers in OFFER_FILTERS else "any",
            mine=mine,
            product_line=product_line_service.parse_filter(product_line),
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
    condition = product_line_service.filter_condition(filters.product_line, procurement_product_line, Procurement.id)
    if condition is not None:
        query = query.where(condition)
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


# --- writing ------------------------------------------------------------------
# Shared by the web forms and the API. Each function validates, changes and commits;
# invalid input raises ValidationFailed (nothing is changed), a state clash raises Conflict.

MAX_MONEY_CENTS = 999_999_999_999  # 9.999.999.999,99 €
MAX_TITLE = 255
MAX_REFERENCE = 64
MAX_REASON = 5000
MAX_NOTES = 2000
OFFER_STATUSES = ("pending", Offer.STATUS_RECEIVED, Offer.STATUS_NO_OFFER)


def normalise_reference_no(value: str | None) -> str:
    """Trim and upper-case, so "vg.2026.114s" and "VG.2026.114S" are the same number."""
    return (value or "").strip().upper()


def reference_format_hint(template: str) -> tuple[str, str]:
    """(format, example) for the REFERENCE_PREFIX template, e.g. ("VG.Jahr.ID", "VG.2026.114S")."""
    fmt = reference.describe_format(template, {"year": str(_l("year"))}, str(_l("ID")))
    return fmt, reference.render_prefix(template, date.today().year) + "114S"


def reference_no_error(value: str, template: str, exclude_id: int | None = None):
    """The message for an invalid or taken reference number, or None. `value` is normalised."""
    if not value:
        return _l("This field is required.")
    if len(value) > MAX_REFERENCE:
        return _l("At most %(max)s characters.", max=MAX_REFERENCE)
    if not reference.reference_re(template).match(value):
        fmt, example = reference_format_hint(template)
        return _l("Use the format %(format)s, e.g. %(example)s.", format=fmt, example=example)
    query = select(Procurement.id).where(Procurement.reference_no == value)
    if exclude_id is not None:
        query = query.where(Procurement.id != exclude_id)
    if db.session.scalar(query) is not None:
        return _l("This reference number is already in use.")
    return None


@dataclass
class ProcurementData:
    reference_no: str
    title: str
    description: str
    cost_estimate_cents: int
    vat_rate: Decimal


def save_procurement(
    procurement: Procurement | None, data: ProcurementData, template: str, user_id: int | None = None,
    product_line_ids: list[int] | None = None,
) -> Procurement:
    """Create (procurement=None, created by user_id) or update a procurement.

    `product_line_ids` replaces the linked product lines; None leaves them unchanged.
    """
    data.reference_no = normalise_reference_no(data.reference_no)
    data.title = (data.title or "").strip()
    data.description = (data.description or "").strip()
    errors: dict = {}
    if msg := reference_no_error(data.reference_no, template, procurement.id if procurement else None):
        add_error(errors, "reference_no", msg)
    if not data.title:
        add_error(errors, "title", _l("This field is required."))
    elif len(data.title) > MAX_TITLE:
        add_error(errors, "title", _l("At most %(max)s characters.", max=MAX_TITLE))
    if not 0 <= data.cost_estimate_cents <= MAX_MONEY_CENTS:
        add_error(errors, "cost_estimate_cents", _l("Must not be negative."))
    if not Decimal(0) <= data.vat_rate <= Decimal(100):
        add_error(errors, "vat_rate", _l("Must be between 0 and 100."))
    lines = None
    if product_line_ids is not None:
        lines = product_line_service.resolve_ids(product_line_ids, procurement.product_lines if procurement else [], errors)
    raise_if(errors)

    if procurement is None:
        procurement = Procurement(created_by_id=user_id)
        db.session.add(procurement)
    procurement.reference_no = data.reference_no
    procurement.title = data.title
    procurement.description = data.description
    procurement.cost_estimate_cents = data.cost_estimate_cents
    procurement.vat_rate = data.vat_rate
    if lines is not None:
        procurement.product_lines = lines
    try:
        db.session.commit()
    except IntegrityError:  # a concurrent request took the number
        db.session.rollback()
        raise ValidationFailed({"reference_no": [_l("This reference number is already in use.")]})
    return procurement


def delete_procurement(procurement: Procurement) -> None:
    """Deletes its suppliers and offers as well (cascade)."""
    db.session.delete(procurement)
    db.session.commit()


def clear_award(procurement: Procurement) -> None:
    """Clearing the award also clears the date and the reason. Does not commit."""
    procurement.awarded_supplier = None
    procurement.awarded_at = None
    procurement.award_reason = ""


@dataclass
class OfferData:
    status: str  # pending | received | no_offer
    price_cents: int | None = None  # net; required for received, ignored otherwise
    received_at: date | None = None
    notes: str = ""


def validate_offer(data: OfferData) -> dict:
    errors: dict = {}
    if data.status not in OFFER_STATUSES:
        add_error(errors, "status", _l("Not a valid choice."))
    elif data.status == Offer.STATUS_RECEIVED:
        if data.price_cents is None:
            add_error(errors, "price_cents", _l("Enter the net price."))
        elif not 0 <= data.price_cents <= MAX_MONEY_CENTS:
            add_error(errors, "price_cents", _l("Must not be negative."))
    if len(data.notes or "") > MAX_NOTES:
        add_error(errors, "notes", _l("At most %(max)s characters.", max=MAX_NOTES))
    return errors


def apply_offer(supplier: Supplier, data: OfferData) -> None:
    """Set one supplier's offer (already validated). Pending deletes the offer row. Does not commit."""
    if data.status == "pending":
        if supplier.offer is not None:
            db.session.delete(supplier.offer)
            supplier.offer = None
        return
    offer = supplier.offer or Offer(supplier=supplier)
    offer.status = data.status
    offer.price_cents = data.price_cents if data.status == Offer.STATUS_RECEIVED else None
    offer.received_at = data.received_at
    offer.notes = (data.notes or "").strip()
    db.session.add(offer)


def drop_invalid_award(procurement: Procurement) -> Supplier | None:
    """Only a received offer can be awarded: clears the award if the winner's offer no longer is.
    Returns the supplier whose award was removed. Does not commit."""
    db.session.flush()
    awarded = procurement.awarded_supplier
    if awarded is not None and (awarded.offer is None or awarded.offer.status != Offer.STATUS_RECEIVED):
        clear_award(procurement)
        return awarded
    return None


def save_offers(procurement: Procurement, rows: list[tuple[Supplier, OfferData]]) -> Supplier | None:
    """Save several offers at once: all are validated first, nothing is saved if one is invalid.
    Returns the supplier whose award was removed, if any."""
    errors = {}
    for supplier, data in rows:
        if supplier.procurement_id != procurement.id:
            raise ValueError("supplier of another procurement")
        for field, messages in validate_offer(data).items():
            errors[f"{supplier.id}.{field}"] = messages
    raise_if(errors)
    for supplier, data in rows:
        apply_offer(supplier, data)
    removed = drop_invalid_award(procurement)
    db.session.commit()
    return removed


def set_award(procurement: Procurement, supplier_id: int, awarded_at: date | None, reason: str,
              config: Mapping) -> list[AwardHint]:
    """Award to a supplier of this procurement with a received offer. A reason is required when
    award_hint_codes() is not empty. Returns the hints (shown as warnings)."""
    reason = (reason or "").strip()
    result = compare_procurement(procurement, suppliers_of(procurement.id), config)
    row = next((r for r in result.rows if r.supplier_id == supplier_id), None)
    if row is None or row.status != Status.RECEIVED:
        raise ValidationFailed({"supplier_id": [_l("Choose a supplier with a received offer.")]})
    hints = award_hint_codes(result, supplier_id)
    errors: dict = {}
    if hints and not reason:
        add_error(errors, "reason",
                  _l("Enter a reason: the chosen offer is not the lowest or is flagged as unusually low."))
    if len(reason) > MAX_REASON:
        add_error(errors, "reason", _l("At most %(max)s characters.", max=MAX_REASON))
    raise_if(errors)
    procurement.awarded_supplier = db.session.get(Supplier, supplier_id)
    procurement.awarded_at = awarded_at or date.today()
    procurement.award_reason = reason
    db.session.commit()
    return hints


def remove_award(procurement: Procurement) -> bool:
    """Returns whether there was an award."""
    if procurement.awarded_supplier_id is None:
        return False
    clear_award(procurement)
    db.session.commit()
    return True
