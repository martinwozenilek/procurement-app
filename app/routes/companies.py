"""The supplier directory: overview with awards won, detail page, edit, archive, delete."""

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_babel import gettext as _
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..forms import CompanyForm
from ..models import Company
from ..services.companies import SORTS, STATUS_FILTERS, list_query, participations
from ..services.directory import normalise_name

bp = Blueprint("companies", __name__, url_prefix="/companies")

@bp.get("")
def index():
    q = request.args.get("q", "").strip()
    sort = request.args.get("sort", "won")
    sort = sort if sort in SORTS else "won"
    status = request.args.get("status", "active")
    status = status if status in STATUS_FILTERS else "active"
    rows = db.session.execute(list_query(q, status, sort)).all()
    return render_template("companies/index.html", rows=rows, q=q, sort=sort, status=status)


@bp.route("/new", methods=["GET", "POST"])
def new():
    """Add a supplier to the directory without adding it to a procurement."""
    form = CompanyForm()
    if form.validate_on_submit():
        company = Company()
        _fill(company, form)
        db.session.add(company)
        if _commit(form):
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
    if form.validate_on_submit():
        _fill(company, form)
        if _commit(form):
            flash(_("Supplier %(name)s saved.", name=company.name), "success")
            return redirect(url_for("companies.detail", company_id=company.id))
    return render_template("companies/edit.html", company=company, form=form)


@bp.post("/<int:company_id>/archive")
def archive(company_id: int):
    company = db.get_or_404(Company, company_id)
    company.is_active = request.form.get("active") == "1"
    db.session.commit()
    if company.is_active:
        flash(_("Supplier %(name)s reactivated.", name=company.name), "success")
    else:
        flash(_("Supplier %(name)s archived. It is no longer offered for new procurements.", name=company.name),
              "success")
    return redirect(url_for("companies.detail", company_id=company.id))


@bp.post("/<int:company_id>/delete")
def delete(company_id: int):
    company = db.get_or_404(Company, company_id)
    if company.suppliers:
        flash(_("%(name)s takes part in procurements and cannot be deleted. Archive it instead.",
                name=company.name), "error")
        return redirect(url_for("companies.detail", company_id=company.id))
    name = company.name
    db.session.delete(company)
    db.session.commit()
    flash(_("Supplier %(name)s deleted.", name=name), "success")
    return redirect(url_for("companies.index"))


def _fill(company: Company, form: CompanyForm) -> None:
    for field in Company.FIELDS:
        setattr(company, field, getattr(form, field).data or "")
    company.name = " ".join(company.name.split())
    company.name_key = normalise_name(company.name)


def _commit(form: CompanyForm) -> bool:
    """Commit; on a unique-name race, show it as a form error instead of a 500."""
    try:
        db.session.commit()
        return True
    except IntegrityError:
        db.session.rollback()
        form.name.errors.append(_("Another supplier in the directory already has this name."))
        return False
