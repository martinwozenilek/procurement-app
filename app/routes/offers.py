from flask import Blueprint, current_app, flash, redirect, render_template, url_for
from flask_babel import gettext as _
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..forms import OffersForm
from ..models import Offer, Procurement, Supplier
from ..services.comparison import ComparisonConfig, OfferInput, Status, compare

bp = Blueprint("offers", __name__, url_prefix="/procurements/<int:id>/offers")


def _suppliers(procurement_id: int) -> list[Supplier]:
    return list(
        db.session.scalars(
            select(Supplier)
            .where(Supplier.procurement_id == procurement_id)
            .options(selectinload(Supplier.offer))
            .order_by(func.lower(Supplier.name))
        )
    )


def _offer_input(supplier: Supplier) -> OfferInput:
    offer = supplier.offer
    status = Status(offer.status) if offer else Status.PENDING
    return OfferInput(supplier.id, supplier.name, status, offer.price_cents if offer else None)


def _row_data(supplier: Supplier) -> dict:
    offer = supplier.offer
    return {
        "supplier_id": supplier.id,
        "status": offer.status if offer else "pending",
        "price": offer.price_cents if offer else None,
        "received_at": offer.received_at if offer else None,
        "notes": offer.notes if offer else "",
    }


@bp.route("", methods=["GET", "POST"])
def index(id: int):
    """Step 3: one table to enter all offers, with the comparison next to it."""
    procurement = db.get_or_404(Procurement, id)
    suppliers = _suppliers(id)
    by_id = {s.id: s for s in suppliers}

    form = OffersForm()
    if form.validate_on_submit():
        for entry in form.rows:
            supplier = by_id.get(entry.supplier_id.data)
            if supplier is not None:  # ignore suppliers deleted since the page was loaded
                _save(supplier, entry.form)
        db.session.commit()
        flash(_("Offers saved."), "success")
        return redirect(url_for("offers.index", id=id))

    result = compare(
        procurement.cost_estimate_cents,
        procurement.vat_rate,
        [_offer_input(s) for s in suppliers],
        ComparisonConfig.from_mapping(current_app.config),
    )

    if not form.is_submitted():
        for row in result.rows:
            form.rows.append_entry(_row_data(by_id[row.supplier_id]))
    # Pair each result row with its form entry. After a failed POST the entries hold
    # what the user typed; a supplier added in the meantime gets a fresh entry.
    entries = {e.supplier_id.data: e for e in form.rows}
    for row in result.rows:
        if row.supplier_id not in entries:
            entries[row.supplier_id] = form.rows.append_entry(_row_data(by_id[row.supplier_id]))

    return render_template(
        "offers/index.html",
        procurement=procurement,
        result=result,
        form=form,
        entries=entries,
        cfg=current_app.config,
    )


def _save(supplier: Supplier, row) -> None:
    status = row.status.data
    if status == "pending":
        if supplier.offer is not None:
            db.session.delete(supplier.offer)
        return
    offer = supplier.offer or Offer(supplier=supplier)
    offer.status = status
    offer.price_cents = row.price.data if status == Offer.STATUS_RECEIVED else None
    offer.received_at = row.received_at.data
    offer.notes = row.notes.data or ""
    db.session.add(offer)
