"""Lots (Lose): keeping every procurement's lots consistent.

A `before_flush` hook fills in what callers may leave out, so a procurement without lots can be
built as before (seed data, tests, the API):
- a new procurement without lots gets lot 1;
- a new supplier without lots is asked for all lots of its procurement;
- a new offer without a lot belongs to the one lot of a procurement without lots.
"""

from sqlalchemy import event
from sqlalchemy.orm import Session

from ..models import Lot, Offer, Procurement, Supplier


@event.listens_for(Session, "before_flush")
def _complete_lots(session: Session, flush_context, instances) -> None:
    new = list(session.new)
    for obj in new:
        if isinstance(obj, Procurement) and not obj.lots:
            obj.lots.append(Lot(number=1))
    for obj in new:
        if isinstance(obj, Supplier) and not obj.lots and obj.procurement is not None:
            obj.lots = list(obj.procurement.lots)
    for obj in new:
        if isinstance(obj, Offer) and obj.lot is None and obj.lot_id is None and obj.supplier is not None:
            lot = obj.supplier.procurement.single_lot if obj.supplier.procurement else None
            if lot is not None:
                obj.lot = lot
