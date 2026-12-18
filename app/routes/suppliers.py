from flask import Blueprint, abort, flash, redirect, render_template, url_for
from flask_babel import gettext as _
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..forms import SupplierForm
from ..models import Procurement, Supplier

bp = Blueprint("suppliers", __name__, url_prefix="/procurements/<int:id>/suppliers")


def _get_supplier(procurement: Procurement, supplier_id: int) -> Supplier:
    supplier = db.get_or_404(Supplier, supplier_id)
    if supplier.procurement_id != procurement.id:
        abort(404)
    return supplier


@bp.route("", methods=["GET", "POST"])
def index(id: int):
    """List the suppliers, with the form to add one on the same page."""
    procurement = db.get_or_404(Procurement, id)
    form = SupplierForm(procurement=procurement)
    if form.validate_on_submit():
        supplier = Supplier(procurement=procurement)
        _fill(supplier, form)
        db.session.add(supplier)
        if _commit(form):
            flash(_("Supplier %(name)s added.", name=supplier.name), "success")
            return redirect(url_for("suppliers.index", id=id))
    suppliers = db.session.scalars(
        select(Supplier)
        .where(Supplier.procurement_id == id)
        .options(selectinload(Supplier.offer))
        .order_by(func.lower(Supplier.name))
    ).all()
    return render_template("suppliers/index.html", procurement=procurement, suppliers=suppliers, form=form)


@bp.route("/<int:supplier_id>/edit", methods=["GET", "POST"])
def edit(id: int, supplier_id: int):
    procurement = db.get_or_404(Procurement, id)
    supplier = _get_supplier(procurement, supplier_id)
    form = SupplierForm(procurement=procurement, supplier=supplier, obj=supplier)
    if form.validate_on_submit():
        _fill(supplier, form)
        if _commit(form):
            flash(_("Supplier %(name)s saved.", name=supplier.name), "success")
            return redirect(url_for("suppliers.index", id=id))
    return render_template("suppliers/edit.html", procurement=procurement, supplier=supplier, form=form)


@bp.post("/<int:supplier_id>/delete")
def delete(id: int, supplier_id: int):
    procurement = db.get_or_404(Procurement, id)
    supplier = _get_supplier(procurement, supplier_id)
    name = supplier.name
    db.session.delete(supplier)
    db.session.commit()
    flash(_("Supplier %(name)s deleted.", name=name), "success")
    return redirect(url_for("suppliers.index", id=id))


def _fill(supplier: Supplier, form: SupplierForm) -> None:
    supplier.name = form.name.data
    for field in ("contact_person", "email", "phone", "address"):
        setattr(supplier, field, getattr(form, field).data or "")


def _commit(form: SupplierForm) -> bool:
    try:
        db.session.commit()
        return True
    except IntegrityError:
        db.session.rollback()
        form.name.errors.append(_("This procurement already has a supplier with this name."))
        return False
