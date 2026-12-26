"""The supplier directory (`Company`): matching names and linking suppliers to companies."""

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from ..models import Company, Supplier


def normalise_name(name: str) -> str:
    """The key that makes company names unique: trimmed, inner whitespace collapsed, case-folded."""
    return " ".join(name.split()).casefold()


def find_company(session: Session, name: str) -> Company | None:
    key = normalise_name(name)
    # Also look at companies added in this session but not flushed yet.
    for obj in session.new:
        if isinstance(obj, Company) and obj.name_key == key:
            return obj
    # No autoflush: callers often have a half-built Supplier pending in the session.
    with session.no_autoflush:
        return session.scalar(select(Company).where(Company.name_key == key))


def find_or_create_company(session: Session, name: str, **fields) -> Company:
    """Return the company with this name (any case), or create it from the given fields.

    An existing company is returned unchanged: the caller decides whether to update it.
    """
    company = find_company(session, name)
    if company is None:
        company = Company(name=" ".join(name.split()), name_key=normalise_name(name))
        for field, value in fields.items():
            setattr(company, field, value or "")
        session.add(company)
    return company


def copy_company_to_supplier(company: Company, supplier: Supplier) -> None:
    for field in Company.FIELDS:
        setattr(supplier, field, getattr(company, field) or "")


def copy_supplier_to_company(supplier: Supplier, company: Company) -> None:
    for field in Company.FIELDS:
        setattr(company, field, getattr(supplier, field) or "")
    company.name_key = normalise_name(supplier.name)


@event.listens_for(Session, "before_flush")
def _link_new_suppliers(session: Session, flush_context, instances) -> None:
    """Every supplier belongs to a company: link new ones that have none by name."""
    for obj in list(session.new):
        if isinstance(obj, Supplier) and obj.company is None and obj.company_id is None:
            obj.company = find_or_create_company(
                session,
                obj.name,
                **{f: getattr(obj, f) for f in Company.FIELDS if f != "name"},
            )
