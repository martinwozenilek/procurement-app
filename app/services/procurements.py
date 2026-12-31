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
from ..models import Lot, Offer, Procurement, Supplier, procurement_product_line, supplier_lot
from . import product_lines as product_line_service
from . import reference
from .comparison import AwardTotal, ComparisonConfig, ComparisonResult, OfferInput, Status, award_total, compare
from .errors import Conflict, ValidationFailed, add_error, raise_if

# List filters. The defaults show what still needs work.
# open = not every lot awarded yet (includes partial); partial = some lots awarded, not all
AWARD_FILTERS = ("open", "partial", "awarded", "all")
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
    """Rows of (Procurement, supplier_count, offer_count, best_price_cents, lot_count, awarded_lots),
    newest first. The estimate is `Procurement.cost_estimate_cents` (the sum of the lots)."""
    supplier_count = (
        select(func.count(Supplier.id)).where(Supplier.procurement_id == Procurement.id).scalar_subquery()
    )
    offer_count = (
        select(func.count(Offer.id))
        .join(Supplier)
        .where(Supplier.procurement_id == Procurement.id, Offer.status == Offer.STATUS_RECEIVED)
        .scalar_subquery()
    )
    # Pending: a supplier asked for a lot without an Offer row for it.
    pending_count = (
        select(func.count())
        .select_from(supplier_lot)
        .join(Lot, Lot.id == supplier_lot.c.lot_id)
        .outerjoin(Offer, (Offer.supplier_id == supplier_lot.c.supplier_id) & (Offer.lot_id == supplier_lot.c.lot_id))
        .where(Lot.procurement_id == Procurement.id, Offer.id.is_(None))
        .scalar_subquery()
    )
    # Display only (and only shown without lots): the lowest received net price.
    best_price = (
        select(func.min(Offer.price_cents))
        .join(Supplier)
        .where(Supplier.procurement_id == Procurement.id, Offer.status == Offer.STATUS_RECEIVED)
        .scalar_subquery()
    )
    lot_count = select(func.count(Lot.id)).where(Lot.procurement_id == Procurement.id).scalar_subquery()
    awarded_lots = (
        select(func.count(Lot.id))
        .where(Lot.procurement_id == Procurement.id, Lot.awarded_supplier_id.is_not(None))
        .scalar_subquery()
    )
    query = (
        select(
            Procurement,
            supplier_count.label("supplier_count"),
            offer_count.label("offer_count"),
            best_price.label("best_price_cents"),
            lot_count.label("lot_count"),
            awarded_lots.label("awarded_lots"),
        )
        .options(joinedload(Procurement.created_by),
                 selectinload(Procurement.lots).joinedload(Lot.awarded_supplier))
        .order_by(Procurement.created_at.desc(), Procurement.id.desc())
    )
    if filters.award == "open":
        query = query.where(awarded_lots < lot_count)
    elif filters.award == "partial":
        query = query.where(awarded_lots > 0, awarded_lots < lot_count)
    elif filters.award == "awarded":
        query = query.where(awarded_lots == lot_count)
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
    """The procurement's suppliers with their lots and offers, by name (case-insensitive)."""
    return list(
        db.session.scalars(
            select(Supplier)
            .where(Supplier.procurement_id == procurement_id)
            .options(selectinload(Supplier.offers), selectinload(Supplier.lots), selectinload(Supplier.company))
            .order_by(func.lower(Supplier.name))
        )
    )


def suppliers_of_lot(lot: Lot) -> list[Supplier]:
    """The suppliers asked for this lot, by name (case-insensitive)."""
    return [s for s in suppliers_of(lot.procurement_id) if any(x.id == lot.id for x in s.lots)]


def offer_status(supplier: Supplier, lot: Lot | None = None) -> Status:
    offer = supplier.offer_for(lot) if lot is not None else supplier.offer
    return Status(offer.status) if offer else Status.PENDING


def compare_lot(lot: Lot, config: Mapping, suppliers: list[Supplier] | None = None) -> ComparisonResult:
    """The comparison of one lot: its suppliers' offers against its estimate."""
    suppliers = suppliers_of_lot(lot) if suppliers is None else suppliers
    offers = []
    for s in suppliers:
        o = s.offer_for(lot)
        offers.append(OfferInput(s.id, s.name, Status(o.status) if o else Status.PENDING, o.price_cents if o else None))
    return compare(lot.cost_estimate_cents, lot.procurement.vat_rate, offers, ComparisonConfig.from_mapping(config))


def compare_procurement(procurement: Procurement, suppliers: list[Supplier], config: Mapping) -> ComparisonResult:
    """The comparison of a procurement without lots (its one lot)."""
    lot = procurement.single_lot
    if lot is None:
        raise ValueError("procurement has several lots: compare a lot")
    return compare_lot(lot, config, [s for s in suppliers if any(x.id == lot.id for x in s.lots)])


def award_total_of(procurement: Procurement, config: Mapping) -> AwardTotal:
    """Total estimate and the awarded prices of all lots (step 3 header, API)."""
    lots = []
    for lot in procurement.lots:
        offer = lot.awarded_supplier.offer_for(lot) if lot.awarded_supplier else None
        lots.append((lot.cost_estimate_cents, offer.price_cents if offer else None))
    return award_total(lots, ComparisonConfig.from_mapping(config))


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


MAX_LOTS = 50


@dataclass
class LotData:
    """One lot on step 1. `id` None = a new lot. Its position in the list gives its number."""

    id: int | None = None
    title: str = ""
    description: str = ""
    cost_estimate_cents: int = 0


@dataclass
class ProcurementData:
    reference_no: str
    title: str
    description: str
    cost_estimate_cents: int  # without lots: the one lot's estimate; ignored with lots
    vat_rate: Decimal
    has_lots: bool = False
    # With lots: all lots in order (existing ones by id; missing ones are deleted). None = unchanged.
    lots: list[LotData] | None = None
    # Switching lots on (or creating with lots): how many lots there should be at least.
    lot_count: int | None = None


def _validate_lots(data: ProcurementData, procurement: Procurement | None, errors: dict) -> None:
    current = procurement.lots if procurement else []
    if data.has_lots:
        if data.lots is not None:
            known = {lot.id for lot in current}
            for index, row in enumerate(data.lots):
                row.title = " ".join((row.title or "").split())
                row.description = (row.description or "").strip()
                if row.id is not None and row.id not in known:
                    add_error(errors, f"lots.{index}.id", _l("Unknown lot."))
                if len(row.title) > MAX_TITLE:
                    add_error(errors, f"lots.{index}.title", _l("At most %(max)s characters.", max=MAX_TITLE))
                if not 0 <= (row.cost_estimate_cents or 0) <= MAX_MONEY_CENTS:
                    add_error(errors, f"lots.{index}.cost_estimate_cents", _l("Must not be negative."))
        count = data.lot_count
        if count is not None and not 2 <= count <= MAX_LOTS:
            add_error(errors, "lot_count", _l("Between 2 and %(max)s lots.", max=MAX_LOTS))
        rows = len(data.lots) if data.lots is not None else len(current)
        if data.lots is not None and data.lot_count is None and rows < 2:
            add_error(errors, "lots", _l("A procurement with lots needs at least two lots."))
    else:
        if len(current) > 1:
            add_error(errors, "has_lots", _l("Remove the other lots first: only one lot may be left."))
        if not 0 <= data.cost_estimate_cents <= MAX_MONEY_CENTS:
            add_error(errors, "cost_estimate_cents", _l("Must not be negative."))


def _apply_lots(procurement: Procurement, data: ProcurementData) -> None:
    """Make the lots match `data` (already validated). Does not commit."""
    procurement.has_lots = data.has_lots
    if not data.has_lots:
        lot = procurement.lots[0] if procurement.lots else None
        if lot is None:
            lot = Lot(number=1)
            procurement.lots.append(lot)
        lot.cost_estimate_cents = data.cost_estimate_cents
        return
    if data.lots is not None:
        by_id = {lot.id: lot for lot in procurement.lots}
        wanted = []
        for row in data.lots:
            lot = by_id.get(row.id) if row.id is not None else None
            if lot is None:
                lot = Lot(number=2 * _PARKED + len(wanted) + 1)
                procurement.lots.append(lot)
                _ask_all_suppliers(procurement, lot)
            lot.title, lot.description, lot.cost_estimate_cents = row.title, row.description, row.cost_estimate_cents or 0
            wanted.append(lot)
        for lot in list(procurement.lots):
            if lot not in wanted:
                _forget_lot(procurement, lot)
        _renumber(procurement, wanted)
    if not procurement.lots:
        procurement.lots.append(Lot(number=1))
    while data.lot_count and len(procurement.lots) < data.lot_count:
        lot = Lot(number=len(procurement.lots) + 1)
        procurement.lots.append(lot)
        _ask_all_suppliers(procurement, lot)


def _ask_all_suppliers(procurement: Procurement, lot: Lot) -> None:
    """A new lot is offered to every supplier of the procurement (they can be unticked on step 2)."""
    with db.session.no_autoflush:
        for supplier in procurement.suppliers:
            if lot not in supplier.lots:
                supplier.lots.append(lot)


def _forget_lot(procurement: Procurement, lot: Lot) -> None:
    procurement.lots.remove(lot)
    db.session.delete(lot)


_PARKED = 1000  # temporary numbers while renumbering (above MAX_LOTS, so they never clash)


def _renumber(procurement: Procurement, ordered: list[Lot]) -> None:
    """Numbers 1..n in this order. Parks them above MAX_LOTS first so the unique constraint holds."""
    for index, lot in enumerate(ordered, start=1):
        lot.number = _PARKED + index
    db.session.flush()
    for index, lot in enumerate(ordered, start=1):
        lot.number = index
    procurement.lots.sort(key=lambda x: x.number)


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
    _validate_lots(data, procurement, errors)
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
    procurement.vat_rate = data.vat_rate
    if lines is not None:
        procurement.product_lines = lines
    try:
        _apply_lots(procurement, data)  # may flush
        db.session.commit()
    except IntegrityError:  # a concurrent request took the number
        db.session.rollback()
        raise ValidationFailed({"reference_no": [_l("This reference number is already in use.")]})
    return procurement


def delete_procurement(procurement: Procurement) -> None:
    """Deletes its lots, suppliers and offers as well (cascade)."""
    db.session.delete(procurement)
    db.session.commit()


def _lot_field_errors(title: str, description: str, cost_estimate_cents: int, errors: dict) -> None:
    if len(title) > MAX_TITLE:
        add_error(errors, "title", _l("At most %(max)s characters.", max=MAX_TITLE))
    if not 0 <= cost_estimate_cents <= MAX_MONEY_CENTS:
        add_error(errors, "cost_estimate_cents", _l("Must not be negative."))


def add_lot(procurement: Procurement, title: str = "", description: str = "", cost_estimate_cents: int = 0) -> Lot:
    """Append a lot (only with lots). It is offered to every supplier."""
    if not procurement.has_lots:
        raise Conflict(_l("Tick “Several lots” first."), "no_lots")
    if len(procurement.lots) >= MAX_LOTS:
        raise Conflict(_l("At most %(max)s lots.", max=MAX_LOTS), "too_many_lots")
    title, description = " ".join((title or "").split()), (description or "").strip()
    errors: dict = {}
    _lot_field_errors(title, description, cost_estimate_cents, errors)
    raise_if(errors)
    lot = Lot(number=len(procurement.lots) + 1, title=title, description=description,
              cost_estimate_cents=cost_estimate_cents)
    procurement.lots.append(lot)
    _ask_all_suppliers(procurement, lot)
    db.session.commit()
    return lot


def update_lot(lot: Lot, title: str | None = None, description: str | None = None,
               cost_estimate_cents: int | None = None) -> Lot:
    """Change a lot's title, description or estimate (None = unchanged)."""
    title = lot.title if title is None else " ".join(title.split())
    description = lot.description if description is None else description.strip()
    cost = lot.cost_estimate_cents if cost_estimate_cents is None else cost_estimate_cents
    errors: dict = {}
    _lot_field_errors(title, description, cost, errors)
    raise_if(errors)
    lot.title, lot.description, lot.cost_estimate_cents = title, description, cost
    db.session.commit()
    return lot


def lot_usage(lot: Lot) -> dict:
    """What deleting a lot would remove: offers entered and whether it is awarded."""
    return {"offers": len(lot.offers), "awarded": lot.awarded_supplier_id is not None}


def delete_lot(lot: Lot) -> None:
    """Delete a lot with its offers and award; the later lots move up. The last lot stays."""
    procurement = lot.procurement
    if len(procurement.lots) <= 1:
        raise Conflict(_l("A procurement keeps at least one lot."), "last_lot")
    remaining = [x for x in procurement.lots if x is not lot]
    _forget_lot(procurement, lot)
    _renumber(procurement, remaining)
    db.session.commit()


def clear_award(lot: Lot) -> None:
    """Clearing the award also clears the date and the reason. Does not commit."""
    lot.awarded_supplier = None
    lot.awarded_supplier_id = None
    lot.awarded_at = None
    lot.award_reason = ""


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


def apply_offer(supplier: Supplier, lot: Lot, data: OfferData) -> None:
    """Set one supplier's offer for a lot (already validated). Pending deletes it. Does not commit."""
    offer = supplier.offer_for(lot)
    if data.status == "pending":
        if offer is not None:
            supplier.offers.remove(offer)
            db.session.delete(offer)
        return
    if offer is None:
        offer = Offer(supplier=supplier, lot=lot)
    offer.status = data.status
    offer.price_cents = data.price_cents if data.status == Offer.STATUS_RECEIVED else None
    offer.received_at = data.received_at
    offer.notes = (data.notes or "").strip()
    db.session.add(offer)


def drop_invalid_award(lot: Lot) -> Supplier | None:
    """Only a received offer can be awarded: clears the lot's award if the winner's offer no longer is
    (or the winner is no longer asked for the lot). Returns that supplier. Does not commit."""
    db.session.flush()
    awarded = lot.awarded_supplier
    if awarded is None:
        return None
    offer = awarded.offer_for(lot)
    if offer is None or offer.status != Offer.STATUS_RECEIVED or lot not in awarded.lots:
        clear_award(lot)
        return awarded
    return None


def _lot_of(target: Procurement | Lot) -> Lot:
    if isinstance(target, Lot):
        return target
    lot = target.single_lot
    if lot is None:
        raise ValueError("procurement has several lots: pass the lot")
    return lot


def save_offers(target: Lot | Procurement, rows: list[tuple[Supplier, OfferData]]) -> Supplier | None:
    """Save several offers of one lot at once (a procurement without lots stands for its lot): all are
    validated first, nothing is saved if one is invalid. Returns the supplier whose award was removed."""
    lot = _lot_of(target)
    errors = {}
    for supplier, data in rows:
        if supplier.procurement_id != lot.procurement_id or lot not in supplier.lots:
            raise ValueError("supplier not asked for this lot")
        for field, messages in validate_offer(data).items():
            errors[f"{supplier.id}.{field}"] = messages
    raise_if(errors)
    for supplier, data in rows:
        apply_offer(supplier, lot, data)
    removed = drop_invalid_award(lot)
    db.session.commit()
    return removed


def set_award(target: Lot | Procurement, supplier_id: int, awarded_at: date | None, reason: str,
              config: Mapping) -> list[AwardHint]:
    """Award a lot to a supplier asked for it with a received offer. A reason is required when
    award_hint_codes() is not empty. Returns the hints (shown as warnings)."""
    lot = _lot_of(target)
    reason = (reason or "").strip()
    result = compare_lot(lot, config)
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
    lot.awarded_supplier = db.session.get(Supplier, supplier_id)
    lot.awarded_at = awarded_at or date.today()
    lot.award_reason = reason
    db.session.commit()
    return hints


def remove_award(target: Lot | Procurement) -> bool:
    """Returns whether there was an award."""
    lot = _lot_of(target)
    if lot.awarded_supplier_id is None and lot.awarded_supplier is None:
        return False
    clear_award(lot)
    db.session.commit()
    return True
