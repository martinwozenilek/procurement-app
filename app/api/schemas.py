"""Model and comparison objects -> JSON. Machine formats, not the user's locale:
money in integer cents (net unless named gross), rates and percentages as decimal strings,
dates and times in ISO 8601 (times are UTC)."""

from datetime import UTC, date, datetime
from decimal import Decimal

from flask import url_for

from ..models import Company, Lot, Procurement, ProductLine, Supplier, User
from ..services.comparison import ComparisonResult, ComparisonRow, gross


def dec(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def iso_date(value: date | None) -> str | None:
    return value.isoformat() if value else None


def iso_datetime(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite returns the stored UTC time without a zone
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def user_ref(user: User | None) -> dict | None:
    if user is None:
        return None
    return {"username": user.username, "display_name": user.display_name}


def award(lot: Lot) -> dict | None:
    s = lot.awarded_supplier
    if s is None:
        return None
    offer_ = s.offer_for(lot)
    net = offer_.price_cents if offer_ else None
    vat = lot.procurement.vat_rate
    return {
        "lot_id": lot.id,
        "supplier_id": s.id,
        "company_id": s.company_id,
        "supplier_name": s.name,
        "awarded_at": iso_date(lot.awarded_at),
        "reason": lot.award_reason,
        "price_net_cents": net,
        "price_gross_cents": gross(net, vat) if net is not None else None,
    }


def lot_url(lot: Lot) -> str:
    return url_for("api.lot", id=lot.procurement_id, lot_id=lot.id)


def lot(lot_: Lot) -> dict:
    vat = lot_.procurement.vat_rate
    received = [o.price_cents for o in lot_.offers if o.status == "received"]
    return {
        "id": lot_.id,
        "number": lot_.number,
        "title": lot_.title,
        "description": lot_.description,
        "estimate_net_cents": lot_.cost_estimate_cents,
        "estimate_gross_cents": gross(lot_.cost_estimate_cents, vat),
        "supplier_ids": [s.id for s in lot_.suppliers],
        "offers_received": len(received),
        "best_price_net_cents": min(received, default=None),
        "awarded": lot_.awarded_supplier_id is not None,
        "award": award(lot_),
        "url": lot_url(lot_),
    }


def product_line_ref(pl: ProductLine) -> dict:
    return {"id": pl.id, "title": pl.title, "is_active": pl.is_active,
            "url": url_for("api.product_line", product_line_id=pl.id)}


def product_line_summary(pl: ProductLine, company_count: int, procurement_count: int, open_count: int) -> dict:
    return {
        "id": pl.id,
        "title": pl.title,
        "description": pl.description,
        "is_active": pl.is_active,
        "company_count": company_count,
        "procurement_count": procurement_count,
        "open_procurement_count": open_count,
        "created_at": iso_datetime(pl.created_at),
        "updated_at": iso_datetime(pl.updated_at),
        "url": url_for("api.product_line", product_line_id=pl.id),
    }


def procurement_summary(p: Procurement, supplier_count: int, offer_count: int, best_cents: int | None,
                        lot_count: int | None = None, awarded_lots: int | None = None) -> dict:
    return {
        "id": p.id,
        "reference_no": p.reference_no,
        "title": p.title,
        "estimate_net_cents": p.cost_estimate_cents,
        "estimate_gross_cents": gross(p.cost_estimate_cents, p.vat_rate),
        "vat_rate": dec(p.vat_rate),
        "supplier_count": supplier_count,
        "offers_received": offer_count,
        "best_price_net_cents": None if p.has_lots else best_cents,  # per lot with lots
        "has_lots": p.has_lots,
        "award_state": p.award_state,
        "awarded": p.award_state == "awarded",
        "lot_count": len(p.lots),
        "lots_awarded": p.awarded_lot_count,
        "lots": [{"id": x.id, "number": x.number, "title": x.title, "awarded": x.awarded_supplier_id is not None,
                  "url": lot_url(x)} for x in p.lots],
        "product_lines": [product_line_ref(pl) for pl in p.product_lines],
        "created_by": user_ref(p.created_by),
        "created_at": iso_datetime(p.created_at),
        "updated_at": iso_datetime(p.updated_at),
        "url": url_for("api.procurement", id=p.id),
    }


def offer(s: Supplier, lot_: Lot) -> dict:
    o = s.offer_for(lot_)
    net = o.price_cents if o else None
    return {
        "lot_id": lot_.id,
        "lot_number": lot_.number,
        "status": o.status if o else "pending",
        "price_net_cents": net,
        "price_gross_cents": gross(net, lot_.procurement.vat_rate) if net is not None else None,
        "received_at": iso_date(o.received_at) if o else None,
        "notes": o.notes if o else "",
    }


def supplier(s: Supplier, vat_rate: Decimal | None = None) -> dict:
    """A supplier of a procurement with its offer for each lot it is asked for."""
    return {
        "id": s.id,
        "company_id": s.company_id,
        **{f: getattr(s, f) for f in Company.FIELDS},
        "lot_ids": [x.id for x in s.lots],
        "awarded_lot_ids": [x.id for x in s.procurement.lots if x.awarded_supplier_id == s.id],
        "offers": [offer(s, x) for x in s.lots],
    }


def comparison_row(r: ComparisonRow) -> dict:
    return {
        "supplier_id": r.supplier_id,
        "supplier_name": r.supplier_name,
        "status": str(r.status),
        "rank": r.rank,
        "net_cents": r.net_cents,
        "gross_cents": r.gross_cents,
        "delta_estimate_cents": r.delta_estimate_cents,
        "delta_estimate_pct": dec(r.delta_estimate_pct),
        "delta_estimate_level": str(r.delta_estimate_level) if r.delta_estimate_level else None,
        "delta_best_pct": dec(r.delta_best_pct),
        "is_best": r.is_best,
        "unusually_low": r.unusually_low,
        "low_reasons": [
            {"rule": str(x.rule), "pct_below": dec(x.pct_below), "reference_cents": x.reference_cents}
            for x in r.low_reasons
        ],
    }


def comparison(result: ComparisonResult) -> dict:
    return {
        "estimate_net_cents": result.estimate_cents,
        "estimate_gross_cents": result.estimate_gross_cents,
        "best_net_cents": result.best_cents,
        "best_gross_cents": result.best_gross_cents,
        "savings_cents": result.savings_cents,
        "savings_pct": dec(result.savings_pct),
        "count_received": result.count_received,
        "count_no_offer": result.count_no_offer,
        "count_pending": result.count_pending,
        "best_supplier_ids": [r.supplier_id for r in result.best_rows],
        "rows": [comparison_row(r) for r in result.rows],
    }


def award_total(t) -> dict:
    return {
        "estimate_net_cents": t.estimate_cents,
        "lot_count": t.lot_count,
        "lots_awarded": t.lots_awarded,
        "awarded_net_cents": t.awarded_cents,
        "awarded_estimate_net_cents": t.awarded_estimate_cents,
        "delta_net_cents": t.delta_cents,
        "delta_pct": dec(t.delta_pct),
        "delta_level": str(t.delta_level) if t.delta_level else None,
    }


def company_summary(c: Company, participations: int, won: int, won_cents: int, last_award) -> dict:
    return {
        "id": c.id,
        **{f: getattr(c, f) for f in Company.FIELDS},
        "is_active": c.is_active,
        "product_lines": [product_line_ref(pl) for pl in c.product_lines],
        "participations": participations,
        "awards_won": won,
        "awarded_net_cents": won_cents,
        "last_award": iso_date(last_award) if isinstance(last_award, date) else last_award,
        "url": url_for("api.company", company_id=c.id),
    }
