"""The supplier directory: overview with awards won, detail page, edit, archive, delete."""

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_babel import gettext as _

from ..extensions import db
from ..forms import CompanyForm, apply_service_errors, set_product_line_choices
from ..models import Company
from ..services.companies import (
    SORTS, STATUS_FILTERS, delete_company, list_query, participations, save_company, set_active,
)
from ..services.contacts import CONTACT_FIELDS
from ..services.errors import Conflict, ValidationFailed
from ..services.product_lines import all_product_lines, choices_for, parse_filter

bp = Blueprint("companies", __name__, url_prefix="/companies")

@bp.get("")
def index():
    q = request.args.get("q", "").strip()
    sort = request.args.get("sort", "won")
    sort = sort if sort in SORTS else "won"
    status = request.args.get("status", "active")
    status = status if status in STATUS_FILTERS else "active"
    product_line = parse_filter(request.args.get("product_line"))
    rows = db.session.execute(list_query(q, status, sort, product_line)).all()
    return render_template("companies/index.html", rows=rows, q=q, sort=sort, status=status,
                           product_line=product_line, product_lines=all_product_lines())


@bp.route("/new", methods=["GET", "POST"])
def new():
    """Add a supplier to the directory without adding it to a procurement."""
    form = CompanyForm()
    set_product_line_choices(form.product_line_ids, choices_for([]))
    if form.validate_on_submit() and (company := _save(None, form)):
        flash(_("Supplier %(name)s added to the directory.", name=company.name), "success")
        return redirect(url_for("companies.detail", company_id=company.id))
    return render_template("companies/edit.html", company=None, form=form)


@bp.get("/<int:company_id>")
def detail(company_id: int):
    company = db.get_or_404(Company, company_id)
    won, other = participations(company)
    total_net = sum(r.net or 0 for r in won)
    return render_template(
        "companies/detail.html", company=company, won=won, other=other, total_net=total_net
    )


@bp.route("/<int:company_id>/edit", methods=["GET", "POST"])
def edit(company_id: int):
    company = db.get_or_404(Company, company_id)
    form = CompanyForm(company=company, obj=company)
    set_product_line_choices(form.product_line_ids, choices_for(company.product_lines))
    if not form.is_submitted():
        form.product_line_ids.data = [pl.id for pl in company.product_lines]
    if form.validate_on_submit() and _save(company, form):
        flash(_("Supplier %(name)s saved.", name=company.name), "success")
        return redirect(url_for("companies.detail", company_id=company.id))
    return render_template("companies/edit.html", company=company, form=form)


@bp.post("/<int:company_id>/archive")
def archive(company_id: int):
    company = db.get_or_404(Company, company_id)
    set_active(company, request.form.get("active") == "1")
    if company.is_active:
        flash(_("Supplier %(name)s reactivated.", name=company.name), "success")
    else:
        flash(_("Supplier %(name)s archived. It is no longer offered for new procurements.", name=company.name),
              "success")
    return redirect(url_for("companies.detail", company_id=company.id))


@bp.post("/<int:company_id>/delete")
def delete(company_id: int):
    company = db.get_or_404(Company, company_id)
    name = company.name
    try:
        delete_company(company)
    except Conflict as e:
        flash(e.message, "error")
        return redirect(url_for("companies.detail", company_id=company.id))
    flash(_("Supplier %(name)s deleted.", name=name), "success")
    return redirect(url_for("companies.index"))


def _save(company: Company | None, form: CompanyForm) -> Company | None:
    try:
        return save_company(company, {f: getattr(form, f).data for f in CONTACT_FIELDS},
                            product_line_ids=form.product_line_ids.data or [])
    except ValidationFailed as e:
        for msg in apply_service_errors(form, e):
            flash(msg, "error")
        return None
