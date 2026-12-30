"""Product line endpoints (milestone 13b). Thin wrappers around app/services/product_lines.py.

Links are set on the procurement and company endpoints (`product_line_ids`), not here.
"""

from flask import jsonify, request, url_for

from ..extensions import db
from ..models import ProductLine
from ..services import product_lines as service
from . import bp, schemas
from .inputs import Reader, body
from .views import _choice, _page, get_or_404

FIELDS = {"title", "description", "is_active"}


def product_line_body(pl: ProductLine) -> dict:
    row = db.session.execute(service.list_query(status="all").where(ProductLine.id == pl.id)).one()
    result = schemas.product_line_summary(*row)
    result["companies"] = [
        {"id": c.id, "name": c.name, "is_active": c.is_active, "url": url_for("api.company", company_id=c.id)}
        for c in pl.companies
    ]
    result["procurements"] = [
        {"id": p.id, "reference_no": p.reference_no, "title": p.title, "awarded": p.awarded_supplier_id is not None,
         "url": url_for("api.procurement", id=p.id)}
        for p in pl.procurements
    ]
    return result


@bp.get("/product-lines")
def product_lines():
    query = service.list_query(
        q=request.args.get("q", "").strip(),
        status=_choice("status", service.STATUS_FILTERS, "active"),
    )
    rows, meta = _page(query)
    return jsonify(items=[schemas.product_line_summary(*row) for row in rows], **meta)


@bp.get("/product-lines/<int:product_line_id>")
def product_line(product_line_id: int):
    return jsonify(product_line_body(get_or_404(ProductLine, product_line_id, "Product line")))


@bp.post("/product-lines")
def create_product_line():
    r = Reader(body(), FIELDS)
    r.required("title")
    title, description, is_active = r.str("title"), r.str("description", ""), r.bool("is_active", True)
    r.check()
    pl = service.save_product_line(None, title, description, is_active)
    response = jsonify(product_line_body(pl))
    response.status_code = 201
    response.headers["Location"] = url_for("api.product_line", product_line_id=pl.id)
    return response


@bp.patch("/product-lines/<int:product_line_id>")
def update_product_line(product_line_id: int):
    """Only the fields given change. "is_active": false archives it (existing links stay)."""
    pl = get_or_404(ProductLine, product_line_id, "Product line")
    r = Reader(body(), FIELDS)
    title, description, is_active = r.str("title", pl.title), r.str("description", pl.description), r.bool("is_active")
    r.check()
    service.save_product_line(pl, title, description, is_active)
    return jsonify(product_line_body(pl))


@bp.delete("/product-lines/<int:product_line_id>")
def delete_product_line(product_line_id: int):
    """Also allowed with links: only the links are removed."""
    service.delete_product_line(get_or_404(ProductLine, product_line_id, "Product line"))
    return "", 204
