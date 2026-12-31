from dataclasses import dataclass
from datetime import date, datetime

from flask import Blueprint, abort, current_app, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user
from flask_babel import gettext as _

from ..extensions import db
from ..forms import AwardForm, OffersForm, lot_label
from ..models import Lot, Procurement, Supplier
from ..services.comparison import Status, gross
from ..services.errors import ValidationFailed
from ..services.procurements import (
    award_total_of,
    AwardHint, OfferData, award_hint_codes, compare_lot, remove_award, save_offers, set_award, suppliers_of,
    suppliers_of_lot,
)

bp = Blueprint("offers", __name__, url_prefix="/procurements/<int:id>/offers")


def _suppliers(procurement_id: int) -> list[Supplier]:
    return suppliers_of(procurement_id)


def _lot(procurement: Procurement) -> Lot:
    """The lot of this page: `?lot=<number>`, default lot 1 (the only one without lots)."""
    raw = request.args.get("lot", "1")
    number = int(raw) if raw.isdigit() else 0
    lot = next((x for x in procurement.lots if x.number == number), None)
    if lot is None:
        abort(404)
    return lot


def _here(procurement: Procurement, lot: Lot, anchor: str = "") -> str:
    args = {"lot": lot.number} if procurement.has_lots else {}
    return url_for("offers.index", id=procurement.id, **args) + anchor


def _row_data(supplier: Supplier, lot: Lot) -> dict:
    offer = supplier.offer_for(lot)
    return {
        "supplier_id": supplier.id,
        "status": offer.status if offer else "pending",
        "price": offer.price_cents if offer else None,
        "received_at": offer.received_at if offer else None,
        "notes": offer.notes if offer else "",
    }


@bp.route("", methods=["GET", "POST"])
def index(id: int):
    """Step 3, per lot: one table to enter all offers, with the comparison next to it."""
    procurement = db.get_or_404(Procurement, id)
    lot = _lot(procurement)
    suppliers = suppliers_of_lot(lot)
    by_id = {s.id: s for s in suppliers}

    form = OffersForm()
    if form.validate_on_submit():
        rows = [
            (by_id[entry.supplier_id.data], _offer_data(entry.form))
            for entry in form.rows
            if entry.supplier_id.data in by_id  # ignore suppliers removed since the page was loaded
        ]
        awarded = save_offers(lot, rows)  # the form already checked every row
        if awarded is not None:
            # Only a received offer can be awarded.
            flash(_("The award to %(name)s was removed because its offer is no longer marked as received.",
                    name=awarded.name), "warning")
        flash(_("Offers saved."), "success")
        return redirect(_here(procurement, lot))

    result = _compare(lot, suppliers)

    if not form.is_submitted():
        for row in result.rows:
            form.rows.append_entry(_row_data(by_id[row.supplier_id], lot))
    # Pair each result row with its form entry. After a failed POST the entries hold
    # what the user typed; a supplier added in the meantime gets a fresh entry.
    entries = {e.supplier_id.data: e for e in form.rows}
    for row in result.rows:
        if row.supplier_id not in entries:
            entries[row.supplier_id] = form.rows.append_entry(_row_data(by_id[row.supplier_id], lot))

    award_form = _award_form(result)
    if not award_form.is_submitted():
        # Suggest the best offer until an award has been made.
        if lot.awarded_supplier_id is not None:
            award_form.supplier_id.data = str(lot.awarded_supplier_id)
        elif result.best_rows:
            award_form.supplier_id.data = str(result.best_rows[0].supplier_id)
        else:
            award_form.supplier_id.data = ""
        award_form.awarded_at.data = lot.awarded_at or date.today()
        award_form.reason.data = lot.award_reason

    return render_template(
        "offers/index.html",
        procurement=procurement,
        lot=lot,
        lot_label=lot_label,
        result=result,
        form=form,
        entries=entries,
        award_form=award_form,
        award_hints=award_hints(result, lot.awarded_supplier_id),
        cfg=current_app.config,
        total=award_total_of(procurement, current_app.config),
    )


@bp.post("/award")
def award(id: int):
    """Save the award of a lot: one supplier with a received offer, or none."""
    procurement = db.get_or_404(Procurement, id)
    lot = _lot(procurement)
    result = _compare(lot, suppliers_of_lot(lot))
    form = _award_form(result)
    back = _here(procurement, lot, "#award")
    if not form.validate_on_submit():
        flash(_("The award could not be saved. Choose a supplier with a received offer."), "error")
        return redirect(back)
    if not form.supplier_id.data:
        if remove_award(lot):
            flash(_("Award removed."), "success")
        return redirect(back)

    supplier = db.session.get(Supplier, int(form.supplier_id.data))
    try:
        set_award(lot, supplier.id, form.awarded_at.data, form.reason.data or "", current_app.config)
    except ValidationFailed as e:
        for messages in e.fields.values():
            for msg in messages:
                flash(msg, "error")
        return redirect(back)
    # Warnings (not the lowest offer, unusually low) are shown in the award section.
    flash(_("Award to %(name)s saved.", name=supplier.name), "success")
    return redirect(back)


def _compare(lot: Lot, suppliers: list[Supplier]):
    return compare_lot(lot, current_app.config, suppliers)


def _award_form(result) -> AwardForm:
    form = AwardForm(prefix="award")
    # Only received offers can be awarded; the choice list doubles as the validation.
    form.supplier_id.choices = [("", _("No award yet"))] + [
        (str(row.supplier_id), row.supplier_name) for row in result.rows if row.status == Status.RECEIVED
    ]
    return form


def award_hints(result, supplier_id: int | None) -> list[str]:
    """Translated award warnings for the page and the PDF. The rule is in services/procurements.py."""
    texts = {
        AwardHint.NOT_LOWEST: _("The award does not go to the lowest offer. Give the reason for the award."),
        AwardHint.UNUSUALLY_LOW: _(
            "The awarded offer is flagged as unusually low. Check it before awarding (§ 60 VgV, § 44 UVgO)."),
    }
    return [texts[code] for code in award_hint_codes(result, supplier_id)]


def _offer_data(row) -> OfferData:
    return OfferData(
        status=row.status.data, price_cents=row.price.data, received_at=row.received_at.data, notes=row.notes.data or ""
    )


@bp.get("/documentation.pdf")
def documentation(id: int):
    """The procurement documentation (Vergabedokumentation) as a PDF, after the award.

    Generated on every request and not stored; the PDF shows when it was created.
    """
    procurement = db.get_or_404(Procurement, id)
    if procurement.award_state != "awarded":
        flash(_("The documentation can be exported once the award has been made."), "error")
        return redirect(url_for("offers.index", id=id) + "#award")
    return documentation_response(procurement)


def documentation_response(procurement: Procurement, exported_by=None):
    """The PDF response; shared with the API."""
    html = render_documentation_html(procurement, exported_by)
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


@dataclass
class LotSection:
    """One lot in the documentation: its comparison and award."""

    lot: Lot
    result: object
    by_id: dict
    awarded_row: object


def render_documentation_html(procurement: Procurement, exported_by=None) -> str:
    """The HTML the PDF is made from (also used by the tests and the API). One section per lot;
    without lots it reads as before.

    `exported_by` is the user who signs; defaults to the logged-in user.
    """
    user = exported_by or current_user
    suppliers = _suppliers(procurement.id)
    sections = []
    for lot in procurement.lots:
        lot_suppliers = [s for s in suppliers if any(x.id == lot.id for x in s.lots)]
        result = _compare(lot, lot_suppliers)
        sections.append(LotSection(
            lot=lot, result=result, by_id={s.id: s for s in lot_suppliers},
            awarded_row=next((r for r in result.rows if r.supplier_id == lot.awarded_supplier_id), None),
        ))
    estimate = procurement.cost_estimate_cents
    return render_template(
        "pdf/documentation.html",
        procurement=procurement,
        suppliers=sorted(suppliers, key=lambda s: s.name.casefold()),
        sections=sections,
        estimate_cents=estimate,
        estimate_gross_cents=gross(estimate, procurement.vat_rate),
        lot_label=lot_label,
        exported_by=user.display_name or user.username,
        exported_at=datetime.now(),
        organisation=current_app.config.get("ORGANISATION_NAME", ""),
        cfg=current_app.config,
    )
