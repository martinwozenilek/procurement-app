from datetime import date, datetime

from flask import Blueprint, current_app, flash, make_response, redirect, render_template, url_for
from flask_login import current_user
from flask_babel import gettext as _
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..forms import AwardForm, OffersForm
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
        db.session.flush()
        awarded = procurement.awarded_supplier
        if awarded is not None and (awarded.offer is None or awarded.offer.status != Offer.STATUS_RECEIVED):
            # Only a received offer can be awarded.
            _clear_award(procurement)
            flash(_("The award to %(name)s was removed because its offer is no longer marked as received.",
                    name=awarded.name), "warning")
        db.session.commit()
        flash(_("Offers saved."), "success")
        return redirect(url_for("offers.index", id=id))

    result = _compare(procurement, suppliers)

    if not form.is_submitted():
        for row in result.rows:
            form.rows.append_entry(_row_data(by_id[row.supplier_id]))
    # Pair each result row with its form entry. After a failed POST the entries hold
    # what the user typed; a supplier added in the meantime gets a fresh entry.
    entries = {e.supplier_id.data: e for e in form.rows}
    for row in result.rows:
        if row.supplier_id not in entries:
            entries[row.supplier_id] = form.rows.append_entry(_row_data(by_id[row.supplier_id]))

    award_form = _award_form(procurement, result)
    if not award_form.is_submitted():
        # Suggest the best offer until an award has been made.
        if procurement.awarded_supplier_id is not None:
            award_form.supplier_id.data = str(procurement.awarded_supplier_id)
        elif result.best_rows:
            award_form.supplier_id.data = str(result.best_rows[0].supplier_id)
        else:
            award_form.supplier_id.data = ""
        award_form.awarded_at.data = procurement.awarded_at or date.today()
        award_form.reason.data = procurement.award_reason

    return render_template(
        "offers/index.html",
        procurement=procurement,
        result=result,
        form=form,
        entries=entries,
        award_form=award_form,
        award_hints=award_hints(result, procurement.awarded_supplier_id),
        cfg=current_app.config,
    )


@bp.post("/award")
def award(id: int):
    """Save the award: one supplier with a received offer, or none."""
    procurement = db.get_or_404(Procurement, id)
    result = _compare(procurement, _suppliers(id))
    form = _award_form(procurement, result)
    if not form.validate_on_submit():
        flash(_("The award could not be saved. Choose a supplier with a received offer."), "error")
        return redirect(url_for("offers.index", id=id) + "#award")
    if not form.supplier_id.data:
        if procurement.awarded_supplier_id is not None:
            _clear_award(procurement)
            db.session.commit()
            flash(_("Award removed."), "success")
        return redirect(url_for("offers.index", id=id) + "#award")

    supplier = db.session.get(Supplier, int(form.supplier_id.data))
    if award_hints(result, supplier.id) and not form.reason.data:
        flash(_("Enter a reason: the chosen offer is not the lowest or is flagged as unusually low."), "error")
        return redirect(url_for("offers.index", id=id) + "#award")
    procurement.awarded_supplier = supplier
    procurement.awarded_at = form.awarded_at.data or date.today()
    procurement.award_reason = form.reason.data or ""
    db.session.commit()
    # Warnings (not the lowest offer, unusually low) are shown in the award section.
    flash(_("Award to %(name)s saved.", name=supplier.name), "success")
    return redirect(url_for("offers.index", id=id) + "#award")


def _compare(procurement: Procurement, suppliers: list[Supplier]):
    return compare(
        procurement.cost_estimate_cents,
        procurement.vat_rate,
        [_offer_input(s) for s in suppliers],
        ComparisonConfig.from_mapping(current_app.config),
    )


def _award_form(procurement: Procurement, result) -> AwardForm:
    form = AwardForm(prefix="award")
    # Only received offers can be awarded; the choice list doubles as the validation.
    form.supplier_id.choices = [("", _("No award yet"))] + [
        (str(row.supplier_id), row.supplier_name) for row in result.rows if row.status == Status.RECEIVED
    ]
    return form


def award_hints(result, supplier_id: int | None) -> list[str]:
    """Warnings about awarding to this supplier. They make a reason required, nothing more."""
    row = next((r for r in result.rows if r.supplier_id == supplier_id), None)
    if row is None:
        return []
    hints = []
    if not row.is_best:
        hints.append(_("The award does not go to the lowest offer. Give the reason for the award."))
    if row.unusually_low:
        hints.append(_("The awarded offer is flagged as unusually low. Check it before awarding (§ 60 VgV, § 44 UVgO)."))
    return hints


def _clear_award(procurement: Procurement) -> None:
    procurement.awarded_supplier = None
    procurement.awarded_at = None
    procurement.award_reason = ""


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


@bp.get("/documentation.pdf")
def documentation(id: int):
    """The procurement documentation (Vergabedokumentation) as a PDF, after the award.

    Generated on every request and not stored; the PDF shows when it was created.
    """
    procurement = db.get_or_404(Procurement, id)
    if procurement.awarded_supplier_id is None:
        flash(_("The documentation can be exported once the award has been made."), "error")
        return redirect(url_for("offers.index", id=id) + "#award")
    html = render_documentation_html(procurement)
    from weasyprint import HTML  # imported here: loading it is slow and only this route needs it

    pdf = HTML(string=html, base_url=current_app.root_path).write_pdf()
    response = make_response(pdf)
    response.headers["Content-Type"] = "application/pdf"
    filename = _("Procurement documentation") + f" {procurement.reference_no}.pdf"
    # inline: opens in the browser's PDF viewer; filename* keeps umlauts (RFC 6266).
    from urllib.parse import quote

    response.headers["Content-Disposition"] = (
        f"inline; filename=\"{procurement.reference_no}.pdf\"; filename*=UTF-8''{quote(filename)}"
    )
    return response


def render_documentation_html(procurement: Procurement) -> str:
    """The HTML the PDF is made from (also used by the tests)."""
    suppliers = _suppliers(procurement.id)
    result = _compare(procurement, suppliers)
    by_id = {s.id: s for s in suppliers}
    awarded_row = next((r for r in result.rows if r.supplier_id == procurement.awarded_supplier_id), None)
    return render_template(
        "pdf/documentation.html",
        procurement=procurement,
        suppliers=sorted(suppliers, key=lambda s: s.name.casefold()),
        result=result,
        by_id=by_id,
        awarded_row=awarded_row,
        exported_by=current_user.display_name or current_user.username,
        exported_at=datetime.now(),
        organisation=current_app.config.get("ORGANISATION_NAME", ""),
        cfg=current_app.config,
    )
