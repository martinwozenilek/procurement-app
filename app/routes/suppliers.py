from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_babel import gettext as _
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..forms import DirectoryPickForm, SupplierForm
from ..models import Company, Procurement, Supplier
from ..services.directory import (
    copy_company_to_supplier,
    copy_supplier_to_company,
    find_or_create_company,
)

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
    # "Save and continue" also adds the supplier typed into the form, then opens step 3.
    # With an empty form there is nothing to save, so it only moves on.
    proceed = request.form.get("action") == "continue"
    if proceed and form.is_submitted() and not _has_input(form):
        return redirect(url_for("offers.index", id=id))
    if form.validate_on_submit():
        supplier = Supplier(procurement=procurement)
        _fill(supplier, form)
        # A typed name that is already in the directory reuses that company (unchanged);
        # otherwise a new directory entry is created from what was typed.
        supplier.company = find_or_create_company(
            db.session, supplier.name, **{f: getattr(supplier, f) for f in Company.FIELDS if f != "name"}
        )
        db.session.add(supplier)
        if _commit(form):
            flash(_("Supplier %(name)s added.", name=supplier.name), "success")
            return redirect(url_for("offers.index" if proceed else "suppliers.index", id=id))
    suppliers = db.session.scalars(
        select(Supplier)
        .where(Supplier.procurement_id == id)
        .options(selectinload(Supplier.offer))
        .order_by(func.lower(Supplier.name))
    ).all()
    pick_form = DirectoryPickForm(prefix="directory")
    pick_form.company_id.choices = _directory_choices(procurement)
    return render_template(
        "suppliers/index.html", procurement=procurement, suppliers=suppliers, form=form, pick_form=pick_form
    )


def _has_input(form: SupplierForm) -> bool:
    return any((getattr(form, f).data or "").strip() for f in ("name", "contact_person", "email", "phone", "address"))


def _directory_choices(procurement: Procurement) -> list[tuple[int, str]]:
    """Active directory companies that are not in this procurement yet."""
    taken = select(Supplier.company_id).where(Supplier.procurement_id == procurement.id)
    companies = db.session.scalars(
        select(Company)
        .where(Company.is_active, Company.id.not_in(taken))
        .order_by(Company.name_key)
    )
    return [(c.id, c.name) for c in companies]


@bp.post("/from-directory")
def add_from_directory(id: int):
    procurement = db.get_or_404(Procurement, id)
    form = DirectoryPickForm(prefix="directory")
    form.company_id.choices = _directory_choices(procurement)
    if not form.validate_on_submit():
        flash(_("Choose a supplier from the directory."), "error")
        return redirect(url_for("suppliers.index", id=id))
    company = db.session.get(Company, form.company_id.data)
    supplier = Supplier(procurement=procurement, company=company)
    copy_company_to_supplier(company, supplier)
    db.session.add(supplier)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash(_("This procurement already has a supplier with this name."), "error")
        return redirect(url_for("suppliers.index", id=id))
    flash(_("Supplier %(name)s added.", name=supplier.name), "success")
    return redirect(url_for("suppliers.index", id=id))


@bp.route("/<int:supplier_id>/edit", methods=["GET", "POST"])
def edit(id: int, supplier_id: int):
    procurement = db.get_or_404(Procurement, id)
    supplier = _get_supplier(procurement, supplier_id)
    form = SupplierForm(procurement=procurement, supplier=supplier, obj=supplier)
    if form.validate_on_submit():
        _fill(supplier, form)
        if form.update_company.data:
            copy_supplier_to_company(supplier, supplier.company)
        if _commit(form):
            flash(_("Supplier %(name)s saved.", name=supplier.name), "success")
            return redirect(url_for("suppliers.index", id=id))
    return render_template("suppliers/edit.html", procurement=procurement, supplier=supplier, form=form)


@bp.post("/<int:supplier_id>/delete")
def delete(id: int, supplier_id: int):
    procurement = db.get_or_404(Procurement, id)
    supplier = _get_supplier(procurement, supplier_id)
    name = supplier.name
    if procurement.awarded_supplier_id == supplier.id:
        # The FK would set it to NULL as well; doing it here keeps the session in sync.
        procurement.awarded_supplier = None
        procurement.awarded_at = None
        procurement.award_reason = ""
        flash(_("The award to %(name)s was removed.", name=name), "warning")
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
