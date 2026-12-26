from datetime import date
from decimal import Decimal

from flask import Blueprint, current_app, flash, redirect, render_template, url_for
from flask_babel import gettext as _
from flask_login import current_user
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..forms import ProcurementForm, reference_no_template
from ..models import Offer, Procurement, Supplier

bp = Blueprint("procurements", __name__)


@bp.get("/")
def index():
    supplier_count = (
        select(func.count(Supplier.id))
        .where(Supplier.procurement_id == Procurement.id)
        .scalar_subquery()
    )
    offer_count = (
        select(func.count(Offer.id))
        .join(Supplier)
        .where(Supplier.procurement_id == Procurement.id, Offer.status == Offer.STATUS_RECEIVED)
        .scalar_subquery()
    )
    # Display only: the lowest received net price. Ranking and flags live in services/comparison.py.
    best_price = (
        select(func.min(Offer.price_cents))
        .join(Supplier)
        .where(Supplier.procurement_id == Procurement.id, Offer.status == Offer.STATUS_RECEIVED)
        .scalar_subquery()
    )
    rows = db.session.execute(
        select(Procurement, supplier_count, offer_count, best_price)
        .options(joinedload(Procurement.created_by), joinedload(Procurement.awarded_supplier))  # one query
        .order_by(Procurement.created_at.desc(), Procurement.id.desc())
    ).all()
    return render_template("procurements/index.html", rows=rows)


@bp.route("/procurements/new", methods=["GET", "POST"])
def new():
    form = ProcurementForm()
    if not form.is_submitted():
        # The user only types the ID; the year can still be changed.
        form.reference_no.data = reference_no_template(current_app.config["REFERENCE_PREFIX"], date.today().year)
        form.cost_estimate.data = 0
        form.vat_rate.data = Decimal(current_app.config["DEFAULT_VAT_RATE"])
    if form.validate_on_submit():
        procurement = Procurement(created_by_id=current_user.id)
        _fill(procurement, form)
        db.session.add(procurement)
        if _commit(form):
            flash(_("Procurement %(ref)s created.", ref=procurement.reference_no), "success")
            return redirect(url_for("suppliers.index", id=procurement.id))
    return render_template("procurements/form.html", form=form, procurement=None)


@bp.route("/procurements/<int:id>/edit", methods=["GET", "POST"])
def edit(id: int):
    procurement = db.get_or_404(Procurement, id)
    form = ProcurementForm(procurement=procurement)
    if not form.is_submitted():
        form.reference_no.data = procurement.reference_no
        form.title.data = procurement.title
        form.description.data = procurement.description
        form.cost_estimate.data = procurement.cost_estimate_cents
        form.vat_rate.data = procurement.vat_rate
    if form.validate_on_submit():
        _fill(procurement, form)
        if _commit(form):
            flash(_("Changes saved."), "success")
            return redirect(url_for("procurements.edit", id=procurement.id))
    return render_template("procurements/form.html", form=form, procurement=procurement)


@bp.post("/procurements/<int:id>/delete")
def delete(id: int):
    procurement = db.get_or_404(Procurement, id)
    ref = procurement.reference_no
    db.session.delete(procurement)
    db.session.commit()
    flash(_("Procurement %(ref)s deleted.", ref=ref), "success")
    return redirect(url_for("procurements.index"))


def _fill(procurement: Procurement, form: ProcurementForm) -> None:
    procurement.reference_no = form.reference_no.data
    procurement.title = form.title.data.strip()
    procurement.description = (form.description.data or "").strip()
    procurement.cost_estimate_cents = form.cost_estimate.data
    procurement.vat_rate = form.vat_rate.data


def _commit(form: ProcurementForm) -> bool:
    """Commit; on a unique-constraint race, show it as a form error instead of a 500."""
    try:
        db.session.commit()
        return True
    except IntegrityError:
        db.session.rollback()
        form.reference_no.errors.append(_("This reference number is already in use."))
        return False
