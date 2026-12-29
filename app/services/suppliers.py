"""Adding, editing and deleting a procurement's suppliers. Shared by step 2 and the API."""

from flask_babel import lazy_gettext as _l
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import Company, Procurement, Supplier
from .contacts import clean_contact, validate_contact
from .directory import copy_company_to_supplier, copy_supplier_to_company, find_or_create_company, normalise_name
from .errors import Conflict, ValidationFailed, add_error, raise_if
from .procurements import clear_award

DUPLICATE_NAME = _l("This procurement already has a supplier with this name.")
DIRECTORY_NAME_TAKEN = _l("Another supplier in the directory already has this name.")


def supplier_name_error(procurement: Procurement, name: str, exclude_id: int | None = None):
    """Names are unique per procurement, compared case-insensitively."""
    query = select(Supplier.id).where(
        Supplier.procurement_id == procurement.id, func.lower(Supplier.name) == name.lower()
    )
    if exclude_id is not None:
        query = query.where(Supplier.id != exclude_id)
    return DUPLICATE_NAME if db.session.scalar(query) is not None else None


def company_name_error(name: str, exclude_company_id: int | None = None):
    """Directory names are unique after normalise_name()."""
    query = select(Company.id).where(Company.name_key == normalise_name(name))
    if exclude_company_id is not None:
        query = query.where(Company.id != exclude_company_id)
    return DIRECTORY_NAME_TAKEN if db.session.scalar(query) is not None else None


def _in_procurement(procurement: Procurement, company: Company) -> bool:
    return db.session.scalar(
        select(Supplier.id).where(Supplier.procurement_id == procurement.id, Supplier.company_id == company.id)
    ) is not None


def _commit_or_duplicate() -> None:
    try:
        db.session.commit()
    except IntegrityError:  # a concurrent request added the same name
        db.session.rollback()
        raise ValidationFailed({"name": [DUPLICATE_NAME]})


def add_supplier(procurement: Procurement, fields: dict) -> Supplier:
    """Add a typed-in supplier. A name already in the directory reuses that company unchanged;
    otherwise a new directory entry is created from what was typed."""
    data = clean_contact(fields)
    errors: dict = {}
    validate_contact(data, errors)
    if data["name"] and (msg := supplier_name_error(procurement, data["name"])):
        add_error(errors, "name", msg)
    raise_if(errors)
    company = find_or_create_company(db.session, data["name"], **{k: v for k, v in data.items() if k != "name"})
    if company.id is not None and _in_procurement(procurement, company):
        db.session.rollback()
        raise Conflict(_l("This supplier is already part of the procurement."), "already_added")
    supplier = Supplier(procurement=procurement, company=company, **data)
    db.session.add(supplier)
    _commit_or_duplicate()
    return supplier


def add_supplier_from_company(procurement: Procurement, company: Company) -> Supplier:
    """Copy an active directory company into the procurement."""
    if not company.is_active:
        raise ValidationFailed({"company_id": [_l("This supplier is archived.")]})
    if _in_procurement(procurement, company):
        raise Conflict(_l("This supplier is already part of the procurement."), "already_added")
    if msg := supplier_name_error(procurement, company.name):
        raise ValidationFailed({"company_id": [msg]})
    supplier = Supplier(procurement=procurement, company=company)
    copy_company_to_supplier(company, supplier)
    db.session.add(supplier)
    _commit_or_duplicate()
    return supplier


def update_supplier(supplier: Supplier, fields: dict, update_company: bool = False) -> None:
    """Change this procurement's copy; the directory entry only with update_company."""
    data = clean_contact(fields)
    errors: dict = {}
    validate_contact(data, errors)
    if data["name"] and (msg := supplier_name_error(supplier.procurement, data["name"], supplier.id)):
        add_error(errors, "name", msg)
    if update_company and data["name"] and (msg := company_name_error(data["name"], supplier.company_id)):
        add_error(errors, "update_company", msg)
    raise_if(errors)
    for field, value in data.items():
        setattr(supplier, field, value)
    if update_company:
        copy_supplier_to_company(supplier, supplier.company)
    _commit_or_duplicate()


def delete_supplier(supplier: Supplier) -> bool:
    """Deletes the offer too. Returns whether the award (to this supplier) was removed."""
    procurement = supplier.procurement
    removed = procurement.awarded_supplier_id == supplier.id
    if removed:
        # The FK would set it to NULL as well; doing it here keeps the session in sync.
        clear_award(procurement)
    db.session.delete(supplier)
    db.session.commit()
    return removed
