from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_babel import gettext as _
from sqlalchemy import select

from ..extensions import db
from ..forms import DirectoryPickForm, SupplierForm, apply_service_errors, lot_label, set_lot_choices
from ..models import Company, Procurement, Supplier
from ..services.contacts import CONTACT_FIELDS
from ..services.errors import ServiceError, ValidationFailed
from ..services.procurements import suppliers_of
from ..services.suppliers import add_supplier, add_supplier_from_company, delete_supplier, update_supplier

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
    set_lot_choices(form.lot_ids, procurement)
    if not form.is_submitted():
        form.lot_ids.data = [lot.id for lot in procurement.lots]  # new suppliers: all lots
    # "Save and continue" also adds the supplier typed into the form, then opens step 3.
    # With an empty form there is nothing to save, so it only moves on.
    proceed = request.form.get("action") == "continue"
    if proceed and form.is_submitted() and not _has_input(form):
        return redirect(url_for("offers.index", id=id))
    if form.validate_on_submit():
        # A typed name that is already in the directory reuses that company (unchanged);
        # otherwise a new directory entry is created from what was typed.
        supplier = _run(form, lambda: add_supplier(procurement, _fields(form), _lot_ids(procurement, form)))
        if supplier is not None:
            flash(_("Supplier %(name)s added.", name=supplier.name), "success")
            return redirect(url_for("offers.index" if proceed else "suppliers.index", id=id))
    suppliers = suppliers_of(id)
    pick_form = DirectoryPickForm(prefix="directory")
    pick_form.company_id.choices = _directory_choices(procurement)
    set_lot_choices(pick_form.lot_ids, procurement)
    pick_form.lot_ids.data = [lot.id for lot in procurement.lots]
    return render_template(
        "suppliers/index.html", procurement=procurement, suppliers=suppliers, form=form, pick_form=pick_form,
        lot_label=lot_label,
    )


def _lot_ids(procurement: Procurement, form) -> list[int] | None:
    """The ticked lots; None (= all) without lots, where the field is not shown."""
    return (form.lot_ids.data or []) if procurement.has_lots else None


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
    set_lot_choices(form.lot_ids, procurement)
    if not form.validate_on_submit():
        flash(_("Choose a supplier from the directory."), "error")
        return redirect(url_for("suppliers.index", id=id))
    company = db.session.get(Company, form.company_id.data)
    try:
        supplier = add_supplier_from_company(procurement, company, _lot_ids(procurement, form))
    except ServiceError as e:
        fields = getattr(e, "fields", {})
        for msg in fields.get("company_id", []) + fields.get("lot_ids", []) or [e.message]:
            flash(msg, "error")
        return redirect(url_for("suppliers.index", id=id))
    flash(_("Supplier %(name)s added.", name=supplier.name), "success")
    return redirect(url_for("suppliers.index", id=id))


@bp.route("/<int:supplier_id>/edit", methods=["GET", "POST"])
def edit(id: int, supplier_id: int):
    procurement = db.get_or_404(Procurement, id)
    supplier = _get_supplier(procurement, supplier_id)
    form = SupplierForm(procurement=procurement, supplier=supplier, obj=supplier)
    set_lot_choices(form.lot_ids, procurement)
    if not form.is_submitted():
        form.lot_ids.data = [lot.id for lot in supplier.lots]
    removed = None
    if form.validate_on_submit():
        removed = _run(form, lambda: update_supplier(supplier, _fields(form), form.update_company.data,
                                                     _lot_ids(procurement, form)))
    if removed is not None:
        for lot in removed:
            flash(_("The award of %(lot)s to %(name)s was removed.", lot=lot_label(lot), name=supplier.name), "warning")
        flash(_("Supplier %(name)s saved.", name=supplier.name), "success")
        return redirect(url_for("suppliers.index", id=id))
    return render_template("suppliers/edit.html", procurement=procurement, supplier=supplier, form=form)


@bp.post("/<int:supplier_id>/delete")
def delete(id: int, supplier_id: int):
    procurement = db.get_or_404(Procurement, id)
    supplier = _get_supplier(procurement, supplier_id)
    name = supplier.name
    if delete_supplier(supplier):
        flash(_("The award to %(name)s was removed.", name=name), "warning")
    flash(_("Supplier %(name)s deleted.", name=name), "success")
    return redirect(url_for("suppliers.index", id=id))


def _fields(form: SupplierForm) -> dict:
    return {f: getattr(form, f).data or "" for f in CONTACT_FIELDS}


def _run(form: SupplierForm, action):
    """Run a service call; its errors are shown on the form. Returns the result or None."""
    try:
        return action()
    except ValidationFailed as e:
        for msg in apply_service_errors(form, e):
            flash(msg, "error")
    except ServiceError as e:
        form.name.errors = list(form.name.errors) + [e.message]
    return None
