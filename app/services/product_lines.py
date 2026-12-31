"""Product lines (Produktbereiche): queries and rules shared by the web pages and the API.

Companies and procurements are linked to product lines independently; a link is only a row in
`company_product_line` or `procurement_product_line`.
"""

from flask_babel import lazy_gettext as _l
from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import Lot, Procurement, ProductLine, company_product_line, procurement_product_line
from .directory import normalise_name
from .errors import ValidationFailed, add_error, raise_if

MAX_TITLE = 255
STATUS_FILTERS = ("active", "archived", "all")
NONE = "none"  # list filter value: items without any product line

TITLE_TAKEN = _l("A product line with this title already exists.")


def normalise_title(title: str) -> str:
    """Same rule as company names: trimmed, whitespace collapsed, case-folded."""
    return normalise_name(title)


def title_error(title: str, exclude_id: int | None = None):
    query = select(ProductLine.id).where(ProductLine.title_key == normalise_title(title))
    if exclude_id is not None:
        query = query.where(ProductLine.id != exclude_id)
    return TITLE_TAKEN if db.session.scalar(query) is not None else None


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def list_query(q: str = "", status: str = "active") -> Select:
    """Rows of (ProductLine, company_count, procurement_count, open_count), by title."""
    company_count = (
        select(func.count()).select_from(company_product_line)
        .where(company_product_line.c.product_line_id == ProductLine.id).scalar_subquery()
    )
    procurement_count = (
        select(func.count()).select_from(procurement_product_line)
        .where(procurement_product_line.c.product_line_id == ProductLine.id).scalar_subquery()
    )
    # Open = not every lot awarded yet.
    has_open_lot = (
        select(Lot.id)
        .where(Lot.procurement_id == procurement_product_line.c.procurement_id, Lot.awarded_supplier_id.is_(None))
        .exists()
    )
    open_count = (
        select(func.count()).select_from(procurement_product_line)
        .where(procurement_product_line.c.product_line_id == ProductLine.id, has_open_lot)
        .scalar_subquery()
    )
    query = select(
        ProductLine,
        company_count.label("company_count"),
        procurement_count.label("procurement_count"),
        open_count.label("open_count"),
    ).order_by(ProductLine.title_key)
    if q:
        query = query.where(ProductLine.title_key.like(_like(normalise_title(q)), escape="\\"))
    if status == "active":
        query = query.where(ProductLine.is_active)
    elif status == "archived":
        query = query.where(~ProductLine.is_active)
    return query


def all_product_lines() -> list[ProductLine]:
    """Every product line by title (for the list filters, archived ones included)."""
    return list(db.session.scalars(select(ProductLine).order_by(ProductLine.title_key)))


def choices_for(linked: list[ProductLine]) -> list[ProductLine]:
    """What a company or procurement can be assigned to: active ones plus those already linked."""
    linked_ids = {pl.id for pl in linked}
    return [pl for pl in all_product_lines() if pl.is_active or pl.id in linked_ids]


def resolve_ids(ids, linked: list[ProductLine], errors: dict, field: str = "product_line_ids") -> list[ProductLine]:
    """The product lines for these IDs. Unknown IDs, and archived ones not linked already, are errors."""
    wanted = list(dict.fromkeys(ids))  # keep order, drop duplicates
    found = {pl.id: pl for pl in db.session.scalars(select(ProductLine).where(ProductLine.id.in_(wanted)))}
    linked_ids = {pl.id for pl in linked}
    result = []
    for pid in wanted:
        pl = found.get(pid)
        if pl is None:
            add_error(errors, field, _l("Product line %(id)s does not exist.", id=pid))
        elif not pl.is_active and pid not in linked_ids:
            add_error(errors, field, _l("Product line %(title)s is archived.", title=pl.title))
        else:
            result.append(pl)
    return result


def parse_filter(value: str | None) -> int | str | None:
    """A list filter value: None (all), "none" or the ID of an existing product line.

    Unknown values fall back to None, as the web lists do for their other filters.
    """
    if value == NONE:
        return NONE
    if value and value.isdigit() and db.session.get(ProductLine, int(value)) is not None:
        return int(value)
    return None


def filter_condition(value: int | str | None, link_table, id_column):
    """A WHERE condition for `id_column` (Company.id or Procurement.id), or None for no filter."""
    if value is None:
        return None
    owner = next(c for c in link_table.c if c.name != "product_line_id")
    if value == NONE:
        return ~select(owner).where(owner == id_column).exists()
    return select(owner).where(owner == id_column, link_table.c.product_line_id == value).exists()


# --- writing ------------------------------------------------------------------

def save_product_line(product_line: ProductLine | None, title: str, description: str = "",
                      is_active: bool | None = None) -> ProductLine:
    """Create (product_line=None) or update a product line."""
    title = " ".join((title or "").split())
    description = (description or "").strip()
    errors: dict = {}
    if not title:
        add_error(errors, "title", _l("This field is required."))
    elif len(title) > MAX_TITLE:
        add_error(errors, "title", _l("At most %(max)s characters.", max=MAX_TITLE))
    elif msg := title_error(title, product_line.id if product_line else None):
        add_error(errors, "title", msg)
    raise_if(errors)
    if product_line is None:
        product_line = ProductLine()
        db.session.add(product_line)
    product_line.title = title
    product_line.title_key = normalise_title(title)
    product_line.description = description
    if is_active is not None:
        product_line.is_active = is_active
    try:
        db.session.commit()
    except IntegrityError:  # a concurrent request took the title
        db.session.rollback()
        raise ValidationFailed({"title": [TITLE_TAKEN]})
    return product_line


def set_active(product_line: ProductLine, active: bool) -> None:
    """Archived product lines are no longer offered for assignment; their links stay."""
    product_line.is_active = active
    db.session.commit()


def link_counts(product_line: ProductLine) -> tuple[int, int]:
    """(companies, procurements) linked to it."""
    companies = db.session.scalar(
        select(func.count()).select_from(company_product_line)
        .where(company_product_line.c.product_line_id == product_line.id)
    )
    procurements = db.session.scalar(
        select(func.count()).select_from(procurement_product_line)
        .where(procurement_product_line.c.product_line_id == product_line.id)
    )
    return companies, procurements


def delete_product_line(product_line: ProductLine) -> None:
    """Allowed with links: only the links are removed (ON DELETE CASCADE), never companies or procurements."""
    db.session.delete(product_line)
    db.session.commit()
