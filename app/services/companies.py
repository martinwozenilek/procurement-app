"""Supplier directory queries shared by the web pages and the API."""

from dataclasses import dataclass

from flask_babel import lazy_gettext as _l
from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased, selectinload

from ..extensions import db
from ..models import Company, Offer, Procurement, Supplier, company_product_line
from . import product_lines as product_line_service
from .comparison import gross
from .directory import normalise_name
from .errors import Conflict, ValidationFailed, add_error, raise_if

SORTS = ("won", "name")
STATUS_FILTERS = ("active", "archived", "all")


def won_stats():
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


def list_query(q: str = "", status: str = "active", sort: str = "won", product_line: int | str | None = None) -> Select:
    """Rows of (Company, participations, won, won_cents, last_award)."""
    stats = won_stats()
    participations = select(func.count(Supplier.id)).where(Supplier.company_id == Company.id).scalar_subquery()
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
    condition = product_line_service.filter_condition(product_line, company_product_line, Company.id)
    if condition is not None:
        query = query.where(condition)
    if sort == "won":
        query = query.order_by(won.desc(), Company.name_key)
    else:
        query = query.order_by(Company.name_key)
    return query


@dataclass
class Participation:
    procurement: Procurement
    supplier: Supplier
    net: int | None = None  # awarded net price, only for won procurements
    gross: int | None = None


def participations(company: Company) -> tuple[list[Participation], list[Participation]]:
    """(won, other): won newest award first, other newest procurement first."""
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
            won.append(Participation(p, s, net, gross(net, p.vat_rate) if net is not None else None))
        else:
            other.append(Participation(p, s))
    # Newest award first; equal dates by reference number.
    won.sort(key=lambda r: (r.procurement.awarded_at.toordinal() if r.procurement.awarded_at else 0,
                            r.procurement.reference_no), reverse=True)
    other.sort(key=lambda r: r.procurement.created_at, reverse=True)
    return won, other


# --- writing ------------------------------------------------------------------

def save_company(company: Company | None, fields: dict, is_active: bool | None = None,
                 product_line_ids: list[int] | None = None) -> Company:
    """Create (company=None) or update a directory entry. Existing suppliers keep their copy.

    `product_line_ids` replaces the linked product lines; None leaves them unchanged.
    """
    from .contacts import clean_contact, validate_contact
    from .suppliers import DIRECTORY_NAME_TAKEN, company_name_error

    data = clean_contact(fields)
    errors: dict = {}
    validate_contact(data, errors)
    if data["name"] and (msg := company_name_error(data["name"], company.id if company else None)):
        add_error(errors, "name", msg)
    lines = None
    if product_line_ids is not None:
        lines = product_line_service.resolve_ids(product_line_ids, company.product_lines if company else [], errors)
    raise_if(errors)
    if company is None:
        company = Company()
        db.session.add(company)
    for field, value in data.items():
        setattr(company, field, value)
    company.name_key = normalise_name(company.name)
    if is_active is not None:
        company.is_active = is_active
    if lines is not None:
        company.product_lines = lines
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ValidationFailed({"name": [DIRECTORY_NAME_TAKEN]})
    return company


def set_active(company: Company, active: bool) -> None:
    """Archived companies are no longer offered for new procurements."""
    company.is_active = active
    db.session.commit()


def delete_company(company: Company) -> None:
    """Only without suppliers (the FK is RESTRICT); otherwise archive it."""
    if company.suppliers:
        raise Conflict(
            _l("%(name)s takes part in procurements and cannot be deleted. Archive it instead.", name=company.name),
            "has_suppliers",
        )
    db.session.delete(company)
    db.session.commit()
