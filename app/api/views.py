"""Read-only API routes. Each is a thin wrapper around app/services; no rules live here."""

from datetime import date
from pathlib import Path

from flask import current_app, g, jsonify, request
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import Company, Procurement, ProductLine
from ..services import companies as company_service
from ..services.procurements import (
    AWARD_FILTERS, OFFER_FILTERS, ListFilters, award_hint_codes, compare_procurement, list_query, suppliers_of,
)
from ..services.reference import render_prefix
from . import ApiError, bp, schemas

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
SPEC_PATH = Path(__file__).with_name("openapi.json")


def _choice(name: str, choices: tuple[str, ...], default: str) -> str:
    value = request.args.get(name, default)
    if value not in choices:
        raise ApiError(400, "invalid_parameter", f"'{name}' must be one of: {', '.join(choices)}.",
                       {name: [f"one of {', '.join(choices)}"]})
    return value


def _int(name: str, default: int, minimum: int, maximum: int | None = None) -> int:
    raw = request.args.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = None
    if value is None or value < minimum or (maximum is not None and value > maximum):
        bound = f"{minimum}–{maximum}" if maximum is not None else f">= {minimum}"
        raise ApiError(400, "invalid_parameter", f"'{name}' must be an integer {bound}.", {name: [bound]})
    return value


def _bool(name: str) -> bool:
    raw = request.args.get(name, "0").lower()
    if raw not in ("0", "1", "true", "false"):
        raise ApiError(400, "invalid_parameter", f"'{name}' must be 0/1 or true/false.", {name: ["boolean"]})
    return raw in ("1", "true")


def product_line_filter() -> int | str | None:
    """`product_line`: absent = all, "none" = without product line, or the ID of an existing one."""
    raw = request.args.get("product_line")
    if raw is None or raw == "":
        return None
    if raw == "none":
        return "none"
    if raw.isdigit() and db.session.get(ProductLine, int(raw)) is not None:
        return int(raw)
    raise ApiError(400, "invalid_parameter", "'product_line' must be \"none\" or the ID of a product line.",
                   {"product_line": ["none or a product line ID"]})


def _page(query):
    """Apply limit/offset; returns (rows, meta)."""
    limit = _int("limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    offset = _int("offset", 0, 0)
    total = db.session.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    rows = db.session.execute(query.limit(limit).offset(offset)).all()
    return rows, {"total": total, "limit": limit, "offset": offset}


def single_lot_procurement(p: Procurement) -> Procurement:
    """Offers, comparison and award work per lot; until the lot endpoints exist (milestone 14c) the
    API handles them only for procurements without lots."""
    if p.has_lots:
        raise ApiError(409, "has_lots", "This procurement has several lots; offers, comparison and award per lot "
                       "are not available in the API yet.")
    return p


def get_or_404(model, id_: int, what: str):
    return _get(model, id_, what)


def _get(model, id_: int, what: str):
    obj = db.session.get(model, id_)
    if obj is None:
        raise ApiError(404, "not_found", f"{what} {id_} not found.")
    return obj


@bp.get("/me")
def me():
    user = g.api_user
    return jsonify(
        username=user.username, display_name=user.display_name, language=user.language,
        token={"prefix": g.api_token.token_prefix, "name": g.api_token.name},
    )


@bp.get("/config")
def config():
    """Settings a client needs to interpret the data (read-only)."""
    cfg = current_app.config
    return jsonify(
        reference_prefix=cfg["REFERENCE_PREFIX"],
        reference_prefix_current_year=render_prefix(cfg["REFERENCE_PREFIX"], date.today().year),
        default_vat_rate=str(cfg["DEFAULT_VAT_RATE"]),
        min_suppliers=cfg["MIN_SUPPLIERS"],
        unusually_low_vs_next_pct=str(cfg["UNUSUALLY_LOW_VS_NEXT_PCT"]),
        unusually_low_vs_estimate_pct=str(cfg["UNUSUALLY_LOW_VS_ESTIMATE_PCT"]),
        delta_green_max_pct=str(cfg["DELTA_GREEN_MAX_PCT"]),
        delta_yellow_max_pct=str(cfg["DELTA_YELLOW_MAX_PCT"]),
        procedure="verhandlungsvergabe_ohne_teilnahmewettbewerb",
    )


@bp.get("/procurements")
def procurements():
    # Unlike the web list, the API defaults to all procurements and rejects unknown values.
    filters = ListFilters(
        award=_choice("award", AWARD_FILTERS, "all"),
        offers=_choice("offers", OFFER_FILTERS, "any"),
        mine=_bool("mine"),
        q=request.args.get("q", "").strip(),
        product_line=product_line_filter(),
    )
    rows, meta = _page(list_query(filters, g.api_user.id).options(selectinload(Procurement.product_lines)))
    return jsonify(items=[schemas.procurement_summary(*row) for row in rows], **meta)


@bp.get("/procurements/<int:id>")
def procurement(id: int):
    return jsonify(procurement_body(_get(Procurement, id, "Procurement")))


def procurement_body(p: Procurement) -> dict:
    suppliers = suppliers_of(p.id)
    received = [s for s in suppliers if s.offer and s.offer.status == "received"]
    body = schemas.procurement_summary(
        p, len(suppliers), len(received), min((s.offer.price_cents for s in received), default=None)
    )
    body["description"] = p.description
    body["suppliers"] = [schemas.supplier(s, p.vat_rate) for s in suppliers]
    body["below_min_suppliers"] = 0 < len(suppliers) < current_app.config["MIN_SUPPLIERS"]
    return body


@bp.get("/procurements/<int:id>/comparison")
def comparison(id: int):
    """The ranking and flags exactly as step 3 shows them, plus the award hints.

    `award_hints` are for the current award; `hints_by_supplier` say for each received offer
    whether awarding it would need a reason.
    """
    p = single_lot_procurement(_get(Procurement, id, "Procurement"))
    result = compare_procurement(p, suppliers_of(p.id), current_app.config)
    body = schemas.comparison(result)
    body["awarded_supplier_id"] = p.awarded_supplier_id
    body["award_hints"] = [str(h) for h in award_hint_codes(result, p.awarded_supplier_id)]
    body["hints_by_supplier"] = {
        str(r.supplier_id): [str(h) for h in award_hint_codes(result, r.supplier_id)]
        for r in result.rows if r.rank is not None
    }
    return jsonify(body)


@bp.get("/procurements/<int:id>/documentation.pdf")
def documentation(id: int):
    """The Vergabedokumentation, signed with the token user's name, in their language."""
    p = _get(Procurement, id, "Procurement")
    if p.awarded_supplier_id is None:
        raise ApiError(409, "not_awarded", "The documentation can be exported once the award has been made.")
    from ..routes.offers import documentation_response

    return documentation_response(p, exported_by=g.api_user)


@bp.get("/companies")
def companies():
    query = company_service.list_query(
        q=request.args.get("q", "").strip(),
        status=_choice("status", company_service.STATUS_FILTERS, "active"),
        sort=_choice("sort", company_service.SORTS, "name"),
        product_line=product_line_filter(),
    )
    rows, meta = _page(query.options(selectinload(Company.product_lines)))
    return jsonify(items=[schemas.company_summary(*row) for row in rows], **meta)


@bp.get("/companies/<int:company_id>")
def company(company_id: int):
    return jsonify(company_body(_get(Company, company_id, "Company")))


def company_body(c: Company) -> dict:
    won, other = company_service.participations(c)

    def item(r):
        p = r.procurement
        return {
            "procurement_id": p.id, "reference_no": p.reference_no, "title": p.title,
            "supplier_id": r.supplier.id, "awarded_at": schemas.iso_date(r.lot.awarded_at if r.lot else None),
            "lot_id": r.lot.id if r.lot else None, "lot_number": r.lot.number if r.lot else None,
            "price_net_cents": r.net, "price_gross_cents": r.gross,
            "url": f"/api/v1/procurements/{p.id}",
        }

    stats = db.session.execute(company_service.list_query(status="all").where(Company.id == c.id)).one()
    body = schemas.company_summary(*stats)
    body["won"] = [item(r) for r in won]
    body["other"] = [
        {**item(r), "awarded_at": None, "price_net_cents": None, "price_gross_cents": None,
         "awarded_to_other": r.procurement.award_state != "open"}
        for r in other
    ]
    return body


@bp.get("/openapi.json")
def openapi():
    return current_app.response_class(SPEC_PATH.read_text(), mimetype="application/json")
