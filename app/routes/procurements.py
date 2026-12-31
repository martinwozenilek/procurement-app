from datetime import date
from decimal import Decimal

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_babel import gettext as _
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..forms import (
    ProcurementForm, apply_service_errors, reference_format_hint, reference_no_template, set_product_line_choices,
)
from ..models import Lot, Procurement
from ..services.errors import Conflict, ValidationFailed
from ..services.product_lines import all_product_lines, choices_for
from ..services.procurements import (
    ListFilters, LotData, ProcurementData, add_lot, delete_lot, delete_procurement, list_query, lot_usage, save_procurement,
)

bp = Blueprint("procurements", __name__)


@bp.get("/")
def index():
    filters = ListFilters.parse(request.args.get("award"), request.args.get("offers"), request.args.get("mine") == "1",
                                request.args.get("product_line"))
    rows = db.session.execute(list_query(filters, current_user.id)).all()
    # Tells "nothing matches the default filter" apart from "no procurements at all".
    has_any = bool(rows) or db.session.scalar(select(Procurement.id).limit(1)) is not None
    return render_template(
        "procurements/index.html", rows=rows, award=filters.award, offers=filters.offers, mine=filters.mine,
        product_line=filters.product_line, product_lines=all_product_lines(), filtered=not filters.is_default, has_any=has_any,
    )


def _set_choices(form, procurement):
    set_product_line_choices(form.product_line_ids, choices_for(procurement.product_lines if procurement else []))


def _render_form(form, procurement):
    ref_format, ref_example = reference_format_hint()
    usage = {lot.id: lot_usage(lot) for lot in procurement.lots} if procurement else {}
    return render_template("procurements/form.html", form=form, procurement=procurement,
                           ref_format=ref_format, ref_example=ref_example, lot_usage=usage)


@bp.route("/procurements/new", methods=["GET", "POST"])
def new():
    form = ProcurementForm()
    _set_choices(form, None)
    if not form.is_submitted():
        # The user only types the ID; the year can still be changed.
        form.reference_no.data = reference_no_template(current_app.config["REFERENCE_PREFIX"], date.today().year)
        form.cost_estimate.data = 0
        form.vat_rate.data = Decimal(current_app.config["DEFAULT_VAT_RATE"])
    if form.validate_on_submit() and (procurement := _save(None, form)):
        flash(_("Procurement %(ref)s created.", ref=procurement.reference_no), "success")
        if procurement.has_lots:
            # Name the lots and enter their estimates first.
            flash(_("Enter the title and cost estimate of each lot."), "info")
            return redirect(url_for("procurements.edit", id=procurement.id) + "#lots")
        return redirect(url_for("suppliers.index", id=procurement.id))
    return _render_form(form, None)


@bp.route("/procurements/<int:id>/edit", methods=["GET", "POST"])
def edit(id: int):
    procurement = db.get_or_404(Procurement, id)
    form = ProcurementForm(procurement=procurement)
    _set_choices(form, procurement)
    if not form.is_submitted():
        form.reference_no.data = procurement.reference_no
        form.title.data = procurement.title
        form.description.data = procurement.description
        form.cost_estimate.data = procurement.cost_estimate_cents
        form.vat_rate.data = procurement.vat_rate
        form.product_line_ids.data = [pl.id for pl in procurement.product_lines]
        form.has_lots.data = procurement.has_lots
        for lot in procurement.lots if procurement.has_lots else []:
            form.lots.append_entry({"id": lot.id, "title": lot.title, "description": lot.description,
                                    "cost_estimate": lot.cost_estimate_cents})
    if form.validate_on_submit() and _save(procurement, form):
        if request.form.get("action") == "add_lot" and procurement.has_lots:
            try:
                lot = add_lot(procurement)
                flash(_("Lot %(number)s added.", number=lot.number), "success")
            except Conflict as e:
                flash(e.message, "error")
            return redirect(url_for("procurements.edit", id=procurement.id) + "#lots")
        flash(_("Changes saved."), "success")
        if request.form.get("action") == "continue":
            return redirect(url_for("suppliers.index", id=procurement.id))
        return redirect(url_for("procurements.edit", id=procurement.id))
    return _render_form(form, procurement)


@bp.post("/procurements/<int:id>/delete")
def delete(id: int):
    procurement = db.get_or_404(Procurement, id)
    ref = procurement.reference_no
    delete_procurement(procurement)
    flash(_("Procurement %(ref)s deleted.", ref=ref), "success")
    return redirect(url_for("procurements.index"))


@bp.post("/procurements/<int:id>/lots/<int:lot_id>/delete")
def remove_lot(id: int, lot_id: int):
    """Delete a lot (its offers and award too); the later lots move up. Unsaved changes on step 1
    are discarded."""
    procurement = db.get_or_404(Procurement, id)
    lot = db.get_or_404(Lot, lot_id)
    if lot.procurement_id != procurement.id:
        abort(404)
    number = lot.number
    try:
        delete_lot(lot)
        flash(_("Lot %(number)s deleted.", number=number), "success")
    except Conflict as e:
        flash(e.message, "error")
    return redirect(url_for("procurements.edit", id=id) + "#lots")


def _save(procurement: Procurement | None, form: ProcurementForm) -> Procurement | None:
    """Save through the shared service; its errors are shown on the form."""
    has_lots = bool(form.has_lots.data)
    lots = None
    lot_count = None
    if has_lots and procurement is not None and procurement.has_lots:
        lots = [LotData(id=e.form.id.data, title=e.form.title.data or "", description=e.form.description.data or "",
                        cost_estimate_cents=e.form.cost_estimate.data or 0) for e in form.lots]
    elif has_lots:  # creating with lots, or switching lots on: how many
        lot_count = form.lot_count.data or 2
    data = ProcurementData(
        reference_no=form.reference_no.data, title=form.title.data, description=form.description.data or "",
        cost_estimate_cents=form.cost_estimate.data or 0, vat_rate=form.vat_rate.data,
        has_lots=has_lots, lots=lots, lot_count=lot_count,
    )
    try:
        return save_procurement(procurement, data, current_app.config["REFERENCE_PREFIX"], current_user.id,
                                product_line_ids=form.product_line_ids.data or [])
    except ValidationFailed as e:
        for msg in apply_service_errors(form, e, {"cost_estimate_cents": "cost_estimate"}):
            flash(msg, "error")
        return None
