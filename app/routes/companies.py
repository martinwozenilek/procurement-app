"""The supplier directory: overview with awards won, detail page, edit, archive, delete."""

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_babel import gettext as _
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased, selectinload

from ..extensions import db
from ..forms import CompanyForm
from ..models import Company, Offer, Procurement, Supplier
from ..services.comparison import gross
from ..services.directory import normalise_name

bp = Blueprint("companies", __name__, url_prefix="/companies")

SORTS = ("won", "name")
FILTERS = ("active", "archived", "all")


def _won_stats():
    """Per company: number of awards won, total awarded net value, last award date."""
    awarded = aliased(Supplier)
    return (
        select(
            awarded.company_id.label("company_id"),
            func.count(Procurement.id).label("won"),
            func.coalesce(func.sum(Offer.price_cents), 0).label("won_cents"),
            func.max(Procurement.awarded_at).label("last_award"),
        )
        .join(awarded, Procurement.awarded_supplier_id == awarded.id)
        .join(Offer, Offer.supplier_id == awarded.id)
        .group_by(awarded.company_id)
        .subquery()
    )


@bp.get("")
def index():
    q = request.args.get("q", "").strip()
    sort = request.args.get("sort", "won")
    sort = sort if sort in SORTS else "won"
    status = request.args.get("status", "active")
    status = status if status in FILTERS else "active"

    stats = _won_stats()
    participations = (
        select(func.count(Supplier.id)).where(Supplier.company_id == Company.id).scalar_subquery()
    )
    won = func.coalesce(stats.c.won, 0)
    query = select(
        Company,
        participations.label("participations"),
        won.label("won"),
        func.coalesce(stats.c.won_cents, 0).label("won_cents"),
        stats.c.last_award,
    ).outerjoin(stats, stats.c.company_id == Company.id)
    if q:
        pattern = "%" + normalise_name(q).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(Company.name_key.like(pattern, escape="\\"))
    if status == "active":
        query = query.where(Company.is_active)
    elif status == "archived":
        query = query.where(~Company.is_active)
    if sort == "won":
        query = query.order_by(won.desc(), Company.name_key)
    else:
        query = query.order_by(Company.name_key)

    rows = db.session.execute(query).all()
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
    suppliers = db.session.scalars(
        select(Supplier)
        .where(Supplier.company_id == company.id)
        .options(selectinload(Supplier.offer), selectinload(Supplier.procurement))
    ).all()

    won, other = [], []
    for s in suppliers:
        p = s.procurement
        if p.awarded_supplier_id == s.id:
            net = s.offer.price_cents if s.offer else None
            won.append({"procurement": p, "supplier": s, "net": net,
                        "gross": gross(net, p.vat_rate) if net is not None else None})
        else:
            other.append({"procurement": p, "supplier": s})
    # Newest award first; equal dates by reference number.
    won.sort(key=lambda r: (r["procurement"].awarded_at.toordinal() if r["procurement"].awarded_at else 0,
                            r["procurement"].reference_no), reverse=True)
    other.sort(key=lambda r: r["procurement"].created_at, reverse=True)
    total_net = sum(r["net"] or 0 for r in won)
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
