"""Lot endpoints (milestone 14c): the lots of a procurement and, per lot, the comparison, offers
and award. Thin wrappers around app/services/procurements.py; every procurement has at least one
lot (a procurement without lots has exactly one)."""

from flask import current_app, jsonify, url_for

from ..models import Lot, Procurement
from ..services.procurements import (
    OfferData, add_lot, award_hint_codes, compare_lot, delete_lot, remove_award, save_offers, set_award,
    suppliers_of_lot, update_lot,
)
from . import ApiError, bp, schemas
from .inputs import Reader, body
from .views import get_or_404
from .writes import OFFER_ERROR_FIELDS, _api_fields, _created, _no_content, _supplier_of

LOT_FIELDS = {"title", "description", "estimate_net_cents"}
LOT_ERROR_FIELDS = {"cost_estimate_cents": "estimate_net_cents"}


def _lot_of(id: int, lot_id: int) -> tuple[Procurement, Lot]:
    p = get_or_404(Procurement, id, "Procurement")
    lot = get_or_404(Lot, lot_id, "Lot")
    if lot.procurement_id != p.id:
        raise ApiError(404, "not_found", f"Lot {lot_id} not found.")
    return p, lot


@bp.get("/procurements/<int:id>/lots")
def lots(id: int):
    p = get_or_404(Procurement, id, "Procurement")
    return jsonify(items=[schemas.lot(x) for x in p.lots])


@bp.post("/procurements/<int:id>/lots")
def create_lot(id: int):
    """Append a lot (only for a procurement with has_lots). It is offered to every supplier."""
    p = get_or_404(Procurement, id, "Procurement")
    r = Reader(body(), LOT_FIELDS)
    title, description, cost = r.str("title", ""), r.str("description", ""), r.int("estimate_net_cents", 0)
    r.check()
    with _api_fields(LOT_ERROR_FIELDS):
        lot = add_lot(p, title, description, cost)
    return _created(schemas.lot(lot), schemas.lot_url(lot))


@bp.get("/procurements/<int:id>/lots/<int:lot_id>")
def lot(id: int, lot_id: int):
    return jsonify(schemas.lot(_lot_of(id, lot_id)[1]))


@bp.patch("/procurements/<int:id>/lots/<int:lot_id>")
def patch_lot(id: int, lot_id: int):
    _, lot_ = _lot_of(id, lot_id)
    r = Reader(body(), LOT_FIELDS)
    title, description, cost = r.str("title"), r.str("description"), r.int("estimate_net_cents")
    r.check()
    with _api_fields(LOT_ERROR_FIELDS):
        update_lot(lot_, title, description, cost)
    return jsonify(schemas.lot(lot_))


@bp.delete("/procurements/<int:id>/lots/<int:lot_id>")
def remove_lot(id: int, lot_id: int):
    """Deletes the lot with its offers and award; later lots move up. 409 last_lot for the last one."""
    delete_lot(_lot_of(id, lot_id)[1])
    return _no_content()


@bp.get("/procurements/<int:id>/lots/<int:lot_id>/comparison")
def comparison(id: int, lot_id: int):
    """The ranking and flags of one lot exactly as step 3 shows them, plus the award hints.

    `award_hints` are for the current award; `hints_by_supplier` say for each received offer
    whether awarding it would need a reason.
    """
    _, lot_ = _lot_of(id, lot_id)
    result = compare_lot(lot_, current_app.config)
    out = schemas.comparison(result)
    out["lot_id"] = lot_.id
    out["awarded_supplier_id"] = lot_.awarded_supplier_id
    out["award_hints"] = [str(h) for h in award_hint_codes(result, lot_.awarded_supplier_id)]
    out["hints_by_supplier"] = {
        str(r.supplier_id): [str(h) for h in award_hint_codes(result, r.supplier_id)]
        for r in result.rows if r.rank is not None
    }
    return jsonify(out)


@bp.put("/procurements/<int:id>/lots/<int:lot_id>/offers/<int:supplier_id>")
def put_offer(id: int, lot_id: int, supplier_id: int):
    """Set one supplier's offer for this lot. "pending" deletes it. Clears the lot's award if the
    winner's offer is no longer received. The supplier must be asked for the lot (422 otherwise)."""
    p, lot_ = _lot_of(id, lot_id)
    supplier = _supplier_of(p, supplier_id)
    if lot_ not in supplier.lots:
        raise ApiError(422, "validation_failed", "The supplier is not asked for this lot.",
                       {"supplier_id": ["Not asked for this lot (see lot_ids of the supplier)."]})
    r = Reader(body(), {"status", "price_net_cents", "received_at", "notes"})
    r.required("status")
    data = OfferData(
        status=r.str("status"), price_cents=r.int("price_net_cents", nullable=True),
        received_at=r.date("received_at"), notes=r.str("notes", ""),
    )
    r.check()
    with _api_fields(OFFER_ERROR_FIELDS, strip_prefix=True):
        removed = save_offers(lot_, [(supplier, data)])
    return jsonify(offer=schemas.offer(supplier, lot_), award_removed=removed is not None)


@bp.put("/procurements/<int:id>/lots/<int:lot_id>/award")
def put_award(id: int, lot_id: int):
    """Award the lot to a supplier asked for it with a received offer. "reason" is required when
    the offer is not the lowest or is unusually low (see hints_by_supplier in .../comparison)."""
    _, lot_ = _lot_of(id, lot_id)
    r = Reader(body(), {"supplier_id", "awarded_at", "reason"})
    r.required("supplier_id")
    supplier_id, awarded_at, reason = r.int("supplier_id"), r.date("awarded_at"), r.str("reason", "")
    r.check()
    hints = set_award(lot_, supplier_id, awarded_at, reason, current_app.config)
    return jsonify(award=schemas.award(lot_), hints=[str(h) for h in hints],
                   award_state=lot_.procurement.award_state)


@bp.delete("/procurements/<int:id>/lots/<int:lot_id>/award")
def delete_award(id: int, lot_id: int):
    """Clears the lot's award, its date and its reason."""
    return jsonify(award_removed=remove_award(_lot_of(id, lot_id)[1]))
