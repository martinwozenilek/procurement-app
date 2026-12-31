"""Write endpoints (milestone 12b). Each parses the JSON strictly and calls one service function;
the rules (validation, award reason, clearing the award, delete restrictions) live in app/services."""

from contextlib import contextmanager
from decimal import Decimal

from flask import current_app, g, jsonify, url_for

from ..models import Company, Procurement, Supplier
from ..services import companies as company_service
from ..services import suppliers as supplier_service
from ..services.contacts import CONTACT_FIELDS
from ..services.errors import ValidationFailed
from ..services.procurements import (
    OfferData, ProcurementData, delete_procurement, remove_award,
    save_offers, save_procurement, set_award, suppliers_of,
)
from . import bp, schemas
from .inputs import Reader, body
from .views import company_body, get_or_404, procurement_body, single_lot_procurement

PROCUREMENT_FIELDS = {"reference_no", "title", "description", "estimate_net_cents", "vat_rate", "product_line_ids"}
COMPANY_FIELDS = set(CONTACT_FIELDS) | {"is_active", "product_line_ids"}


@contextmanager
def _api_fields(mapping: dict[str, str], strip_prefix: bool = False):
    """Report service errors under the API's field names (e.g. estimate_net_cents)."""
    try:
        yield
    except ValidationFailed as e:
        fields = {}
        for name, messages in e.fields.items():
            if strip_prefix:
                name = name.split(".", 1)[-1]
            fields.setdefault(mapping.get(name, name), []).extend(messages)
        raise ValidationFailed(fields, e.code) from None


PROCUREMENT_ERROR_FIELDS = {"cost_estimate_cents": "estimate_net_cents"}
OFFER_ERROR_FIELDS = {"price_cents": "price_net_cents"}


def _created(payload: dict, location: str):
    response = jsonify(payload)
    response.status_code = 201
    response.headers["Location"] = location
    return response


def _no_content():
    return "", 204


def _supplier_of(procurement: Procurement, supplier_id: int) -> Supplier:
    supplier = get_or_404(Supplier, supplier_id, "Supplier")
    if supplier.procurement_id != procurement.id:
        get_or_404(Supplier, -1, "Supplier")  # 404: a supplier ID of another procurement
    return supplier


def _supplier_body(supplier: Supplier) -> dict:
    return schemas.supplier(supplier, supplier.procurement.vat_rate)


# --- procurements -------------------------------------------------------------

def _procurement_data(r: Reader, current: Procurement | None) -> tuple[ProcurementData, list[int] | None]:
    """The data and product_line_ids (None = keep the current links; a new procurement gets [])."""
    cfg = current_app.config
    data = ProcurementData(
        reference_no=r.str("reference_no", current.reference_no if current else None),
        title=r.str("title", current.title if current else None),
        description=r.str("description", current.description if current else ""),
        cost_estimate_cents=r.int("estimate_net_cents", current.cost_estimate_cents if current else 0),
        vat_rate=r.decimal("vat_rate", current.vat_rate if current else None),
        has_lots=current.has_lots if current else False,
    )
    product_line_ids = r.int_list("product_line_ids", None if current else [])
    if data.vat_rate is None and not r.errors:
        data.vat_rate = Decimal(cfg["DEFAULT_VAT_RATE"])
    r.check()
    return data, product_line_ids


@bp.post("/procurements")
def create_procurement():
    r = Reader(body(), PROCUREMENT_FIELDS)
    r.required("reference_no", "title")
    data, product_line_ids = _procurement_data(r, None)
    with _api_fields(PROCUREMENT_ERROR_FIELDS):
        p = save_procurement(None, data, current_app.config["REFERENCE_PREFIX"], g.api_user.id,
                             product_line_ids=product_line_ids)
    return _created(procurement_body(p), url_for("api.procurement", id=p.id))


@bp.patch("/procurements/<int:id>")
def update_procurement(id: int):
    p = get_or_404(Procurement, id, "Procurement")
    data, product_line_ids = _procurement_data(Reader(body(), PROCUREMENT_FIELDS), p)
    with _api_fields(PROCUREMENT_ERROR_FIELDS):
        save_procurement(p, data, current_app.config["REFERENCE_PREFIX"], product_line_ids=product_line_ids)
    return jsonify(procurement_body(p))


@bp.delete("/procurements/<int:id>")
def delete_procurement_view(id: int):
    delete_procurement(get_or_404(Procurement, id, "Procurement"))
    return _no_content()


# --- suppliers ----------------------------------------------------------------

@bp.get("/procurements/<int:id>/suppliers")
def list_suppliers(id: int):
    p = get_or_404(Procurement, id, "Procurement")
    return jsonify(items=[schemas.supplier(s, p.vat_rate) for s in suppliers_of(p.id)])


@bp.post("/procurements/<int:id>/suppliers")
def add_supplier(id: int):
    """Either {"company_id": ..} (copy from the directory) or the contact fields (typed in)."""
    p = get_or_404(Procurement, id, "Procurement")
    data = body()
    if "company_id" in data:
        r = Reader(data, {"company_id"})
        company_id = r.int("company_id")
        r.check()
        supplier = supplier_service.add_supplier_from_company(p, get_or_404(Company, company_id, "Company"))
    else:
        r = Reader(data, set(CONTACT_FIELDS))
        r.required("name")
        fields = {f: r.str(f, "") for f in CONTACT_FIELDS}
        r.check()
        supplier = supplier_service.add_supplier(p, fields)
    return _created(_supplier_body(supplier), url_for("api.list_suppliers", id=p.id) + f"/{supplier.id}")


@bp.get("/procurements/<int:id>/suppliers/<int:supplier_id>")
def get_supplier(id: int, supplier_id: int):
    p = get_or_404(Procurement, id, "Procurement")
    return jsonify(_supplier_body(_supplier_of(p, supplier_id)))


@bp.patch("/procurements/<int:id>/suppliers/<int:supplier_id>")
def update_supplier(id: int, supplier_id: int):
    """Changes this procurement's copy; the directory entry too only with "update_company": true."""
    p = get_or_404(Procurement, id, "Procurement")
    supplier = _supplier_of(p, supplier_id)
    r = Reader(body(), set(CONTACT_FIELDS) | {"update_company"})
    fields = {f: r.str(f, getattr(supplier, f)) for f in CONTACT_FIELDS}
    update_company = r.bool("update_company", False)
    r.check()
    supplier_service.update_supplier(supplier, fields, update_company)
    return jsonify(_supplier_body(supplier))


@bp.delete("/procurements/<int:id>/suppliers/<int:supplier_id>")
def delete_supplier(id: int, supplier_id: int):
    """Also deletes the offer; removes the award if it went to this supplier."""
    p = get_or_404(Procurement, id, "Procurement")
    removed = supplier_service.delete_supplier(_supplier_of(p, supplier_id))
    return jsonify(deleted=True, award_removed=removed)


# --- offers and award ---------------------------------------------------------

@bp.put("/procurements/<int:id>/offers/<int:supplier_id>")
def put_offer(id: int, supplier_id: int):
    """Set one supplier's offer. "pending" deletes it. Clears the award if the winner's
    offer is no longer received."""
    p = single_lot_procurement(get_or_404(Procurement, id, "Procurement"))
    supplier = _supplier_of(p, supplier_id)
    r = Reader(body(), {"status", "price_net_cents", "received_at", "notes"})
    r.required("status")
    data = OfferData(
        status=r.str("status"), price_cents=r.int("price_net_cents", nullable=True),
        received_at=r.date("received_at"), notes=r.str("notes", ""),
    )
    r.check()
    with _api_fields(OFFER_ERROR_FIELDS, strip_prefix=True):
        removed = save_offers(p, [(supplier, data)])
    return jsonify(offer=schemas.offer(supplier, p.vat_rate), award_removed=removed is not None)


@bp.put("/procurements/<int:id>/award")
def put_award(id: int):
    """Award to a supplier with a received offer. "reason" is required when the offer is not the
    lowest or is unusually low (see hints_by_supplier in /comparison)."""
    p = single_lot_procurement(get_or_404(Procurement, id, "Procurement"))
    r = Reader(body(), {"supplier_id", "awarded_at", "reason"})
    r.required("supplier_id")
    supplier_id, awarded_at, reason = r.int("supplier_id"), r.date("awarded_at"), r.str("reason", "")
    r.check()
    hints = set_award(p, supplier_id, awarded_at, reason, current_app.config)
    return jsonify(award=schemas.award(p), hints=[str(h) for h in hints])


@bp.delete("/procurements/<int:id>/award")
def delete_award(id: int):
    """Clears the award, its date and its reason."""
    return jsonify(award_removed=remove_award(single_lot_procurement(get_or_404(Procurement, id, "Procurement"))))


# --- companies ----------------------------------------------------------------

@bp.post("/companies")
def create_company():
    r = Reader(body(), COMPANY_FIELDS)
    r.required("name")
    fields = {f: r.str(f, "") for f in CONTACT_FIELDS}
    is_active = r.bool("is_active", True)
    product_line_ids = r.int_list("product_line_ids", [])
    r.check()
    c = company_service.save_company(None, fields, is_active, product_line_ids)
    return _created(company_body(c), url_for("api.company", company_id=c.id))


@bp.patch("/companies/<int:company_id>")
def update_company(company_id: int):
    """Existing suppliers keep their copy. "is_active": false archives the company.
    "product_line_ids" replaces the whole set; leave it out to keep the current links."""
    c = get_or_404(Company, company_id, "Company")
    r = Reader(body(), COMPANY_FIELDS)
    fields = {f: r.str(f, getattr(c, f)) for f in CONTACT_FIELDS}
    is_active = r.bool("is_active")
    product_line_ids = r.int_list("product_line_ids")
    r.check()
    company_service.save_company(c, fields, is_active, product_line_ids)
    return jsonify(company_body(c))


@bp.delete("/companies/<int:company_id>")
def delete_company(company_id: int):
    """Only without suppliers (409 has_suppliers otherwise; archive it instead)."""
    company_service.delete_company(get_or_404(Company, company_id, "Company"))
    return _no_content()
