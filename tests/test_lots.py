"""Milestone 14a: lots (Lose) – data model, migration, services and the web pages."""

import sqlite3
from datetime import date
from decimal import Decimal

import pytest
from flask_migrate import downgrade, upgrade
from sqlalchemy import select

from app import create_app
from app.models import Company, Lot, Offer, Procurement, Supplier
from app.services import procurements as svc
from app.services import suppliers as supplier_svc
from app.services.errors import Conflict, ValidationFailed
from default_config import TestConfig


def _with_lots(db, titles=("Notebooks", "Displays", "WLAN"), estimates=(1000_00, 2000_00, 3000_00), ref="VG.2026.10"):
    p = Procurement(reference_no=ref, title="IT", vat_rate=Decimal("19"), has_lots=True)
    p.lots = [Lot(number=i, title=t, cost_estimate_cents=e) for i, (t, e) in enumerate(zip(titles, estimates), 1)]
    db.session.add(p)
    db.session.commit()
    return p


def _supplier(db, p, name, lots=None):
    s = Supplier(procurement=p, name=name, lots=list(p.lots if lots is None else lots))
    db.session.add(s)
    db.session.commit()
    return s


def _offer(db, s, lot, price):
    s.offers.append(Offer(lot=lot, status="received", price_cents=price))
    db.session.commit()


# --- model ----------------------------------------------------------------------

def test_procurement_without_lots_gets_one(db):
    p = Procurement(reference_no="VG.2026.1", title="x", cost_estimate_cents=500)
    s = Supplier(procurement=p, name="A", offer=Offer(status="received", price_cents=400))
    db.session.add_all([p, s])
    db.session.commit()
    assert [lot.number for lot in p.lots] == [1]
    assert p.cost_estimate_cents == 500 and p.single_lot.cost_estimate_cents == 500
    assert s.lots == p.lots and s.offer.lot is p.lots[0]


def test_estimate_is_sum_and_award_state(db):
    p = _with_lots(db)
    assert p.cost_estimate_cents == 6000_00 and p.single_lot is None and p.award_state == "open"
    a = _supplier(db, p, "A")
    _offer(db, a, p.lots[0], 900_00)
    p.lots[0].awarded_supplier = a
    db.session.commit()
    assert p.award_state == "partial" and p.awarded_lot_count == 1
    with pytest.raises(ValueError):
        p.cost_estimate_cents = 1


def test_new_supplier_asked_for_all_lots(db):
    p = _with_lots(db)
    s = Supplier(procurement=p, name="B")
    db.session.add(s)
    db.session.commit()
    assert s.lots == p.lots


# --- services -------------------------------------------------------------------

def _data(**kw):
    d = dict(reference_no="VG.2026.20", title="IT", description="", cost_estimate_cents=0, vat_rate=Decimal("19"))
    d.update(kw)
    return svc.ProcurementData(**d)


def test_create_with_lot_count(app, db):
    p = svc.save_procurement(None, _data(has_lots=True, lot_count=3), "VG")
    assert p.has_lots and [lot.number for lot in p.lots] == [1, 2, 3]


def test_switch_lots_on_keeps_lot_one(app, db):
    p = Procurement(reference_no="VG.2026.20", title="IT", cost_estimate_cents=700)
    a = Supplier(procurement=p, name="A", offer=Offer(status="received", price_cents=600))
    db.session.add_all([p, a])
    db.session.commit()
    p.awarded_supplier = a
    db.session.commit()
    svc.save_procurement(p, _data(has_lots=True, lot_count=2), "VG")
    assert [lot.number for lot in p.lots] == [1, 2]
    assert p.lots[0].awarded_supplier is a and p.lots[0].cost_estimate_cents == 700
    assert a.lots == p.lots  # the new lot is offered to existing suppliers


def test_update_lots_and_untick_rule(app, db):
    p = _with_lots(db, ref="VG.2026.20")
    rows = [svc.LotData(id=lot.id, title=lot.title + "!", cost_estimate_cents=1) for lot in p.lots]
    svc.save_procurement(p, _data(has_lots=True, lots=rows), "VG")
    assert [lot.title for lot in p.lots] == ["Notebooks!", "Displays!", "WLAN!"] and p.cost_estimate_cents == 3
    with app.test_request_context(), pytest.raises(ValidationFailed) as e:
        svc.save_procurement(p, _data(has_lots=False), "VG")
    assert "has_lots" in e.value.fields
    for lot in list(p.lots)[1:]:
        svc.delete_lot(lot)
    svc.save_procurement(p, _data(has_lots=False, cost_estimate_cents=42), "VG")
    assert not p.has_lots and p.cost_estimate_cents == 42


def test_delete_lot_renumbers_and_removes_offers(app, db):
    p = _with_lots(db)
    a = _supplier(db, p, "A")
    _offer(db, a, p.lots[1], 5)
    second, third = p.lots[1], p.lots[2]
    svc.delete_lot(second)
    assert [(lot.number, lot.title) for lot in p.lots] == [(1, "Notebooks"), (2, "WLAN")]
    assert third.number == 2 and a.offers == [] and db.session.scalar(select(Offer)) is None
    svc.delete_lot(p.lots[0])
    with app.test_request_context(), pytest.raises(Conflict):
        svc.delete_lot(p.lots[0])


def test_add_lot(app, db):
    p = _with_lots(db)
    a = _supplier(db, p, "A")
    lot = svc.add_lot(p)
    assert lot.number == 4 and lot in a.lots


def test_offers_and_award_per_lot(app, db):
    p = _with_lots(db)
    one, two = p.lots[0], p.lots[1]
    a, b = _supplier(db, p, "A"), _supplier(db, p, "B", lots=[one])
    svc.save_offers(two, [(a, svc.OfferData("received", 1900_00))])
    assert a.offer_for(two).price_cents == 1900_00 and a.offer_for(one) is None
    with pytest.raises(ValueError):  # b is not asked for lot 2
        svc.save_offers(two, [(b, svc.OfferData("received", 1))])
    svc.save_offers(one, [(a, svc.OfferData("received", 950_00)), (b, svc.OfferData("received", 900_00))])
    cfg = app.config
    assert [r.supplier_id for r in svc.compare_lot(one, cfg).best_rows] == [b.id]
    with app.test_request_context(), pytest.raises(ValidationFailed):
        svc.set_award(one, a.id, None, "", cfg)  # not the lowest: needs a reason
    svc.set_award(one, a.id, date(2026, 12, 1), "Lieferzeit", cfg)
    svc.set_award(two, a.id, None, "", cfg)
    assert one.awarded_supplier is a and two.awarded_supplier is a and p.award_state == "partial"
    # Setting lot 1's offer back to pending removes only lot 1's award.
    assert svc.save_offers(one, [(a, svc.OfferData("pending"))]) is a
    assert one.awarded_supplier is None and two.awarded_supplier is a


def test_unticking_a_lot_deletes_offer_and_award(app, db):
    p = _with_lots(db)
    one = p.lots[0]
    a = _supplier(db, p, "A")
    svc.save_offers(one, [(a, svc.OfferData("received", 950_00))])
    svc.set_award(one, a.id, None, "", app.config)
    removed = supplier_svc.set_supplier_lots(a, [p.lots[1].id])
    assert removed == [one] and one.awarded_supplier is None and a.offer_for(one) is None
    assert a.lots == [p.lots[1]]
    with app.test_request_context(), pytest.raises(ValidationFailed):
        supplier_svc.set_supplier_lots(a, [])


def test_delete_supplier_clears_its_awards(app, db):
    p = _with_lots(db)
    a = _supplier(db, p, "A")
    for lot in p.lots[:2]:
        svc.save_offers(lot, [(a, svc.OfferData("received", lot.cost_estimate_cents))])
        svc.set_award(lot, a.id, None, "", app.config)
    assert supplier_svc.delete_supplier(a) is True
    assert all(lot.awarded_supplier_id is None for lot in p.lots)


def test_list_filters_award_state(app, db):
    open_ = _with_lots(db, ref="VG.2026.1")
    partial = _with_lots(db, ref="VG.2026.2")
    done = Procurement(reference_no="VG.2026.3", title="x", cost_estimate_cents=0)
    db.session.add(done)
    db.session.commit()
    for p, lots in ((partial, partial.lots[:1]), (done, done.lots)):
        s = _supplier(db, p, "A")
        for lot in lots:
            svc.save_offers(lot, [(s, svc.OfferData("received", lot.cost_estimate_cents))])
            svc.set_award(lot, s.id, None, "", app.config)

    def refs(award):
        rows = db.session.execute(svc.list_query(svc.ListFilters(award=award), None)).all()
        return sorted(r[0].reference_no for r in rows)

    assert refs("open") == ["VG.2026.1", "VG.2026.2"]
    assert refs("partial") == ["VG.2026.2"]
    assert refs("awarded") == ["VG.2026.3"]


def test_directory_counts_each_won_lot(app, db):
    from app.services.companies import list_query, participations

    p = _with_lots(db)
    a = _supplier(db, p, "Alpha")
    for lot, price in zip(p.lots[:2], (1000_00, 2000_00)):
        svc.save_offers(lot, [(a, svc.OfferData("received", price))])
        svc.set_award(lot, a.id, None, "", app.config)
    row = db.session.execute(list_query(status="all")).one()
    assert (row.won, row.won_cents) == (2, 3000_00)
    won, other = participations(a.company)
    assert [r.lot.number for r in won] == [2, 1] and other == []


# --- pages ----------------------------------------------------------------------

def _form(**overrides):
    data = {"reference_no": "VG.2026.30", "title": "IT", "description": "", "cost_estimate": "0", "vat_rate": "19"}
    data.update(overrides)
    return data


def test_create_with_lots_page(auth_client, db):
    resp = auth_client.post("/procurements/new", data=_form(has_lots="y", lot_count="3", cost_estimate=""))
    p = db.session.scalar(select(Procurement))
    assert resp.status_code == 302 and resp.headers["Location"].endswith(f"/procurements/{p.id}/edit#lots")
    assert len(p.lots) == 3
    page = auth_client.get(f"/procurements/{p.id}/edit").get_data(as_text=True)
    assert 'name="lots-2-title"' in page and "Los hinzufügen" in page


def test_edit_lots_page_and_add_delete(auth_client, db):
    p = _with_lots(db, ref="VG.2026.30")
    data = _form(has_lots="y")
    for i, lot in enumerate(p.lots):
        data |= {f"lots-{i}-id": str(lot.id), f"lots-{i}-title": f"Los {i}", f"lots-{i}-cost_estimate": "10",
                 f"lots-{i}-description": ""}
    resp = auth_client.post(f"/procurements/{p.id}/edit", data=data | {"action": "add_lot"})
    assert resp.status_code == 302
    assert [lot.title for lot in p.lots] == ["Los 0", "Los 1", "Los 2", ""] and p.cost_estimate_cents == 30_00
    resp = auth_client.post(f"/procurements/{p.id}/lots/{p.lots[0].id}/delete")
    assert resp.status_code == 302 and [lot.title for lot in p.lots] == ["Los 1", "Los 2", ""]
    other = _with_lots(db, ref="VG.2026.31")
    assert auth_client.post(f"/procurements/{p.id}/lots/{other.lots[0].id}/delete").status_code == 404


def test_untick_lots_page_needs_one_lot(auth_client, db):
    p = _with_lots(db, ref="VG.2026.30")
    page = auth_client.post(f"/procurements/{p.id}/edit", data=_form()).get_data(as_text=True)
    assert "nur ein Los" in page and p.has_lots


def test_step2_lot_checkboxes(auth_client, db):
    p = _with_lots(db)
    one, two = p.lots[0], p.lots[1]
    auth_client.post(f"/procurements/{p.id}/suppliers", data={"name": "Alpha", "lot_ids": [str(two.id)]})
    s = db.session.scalar(select(Supplier))
    assert s.lots == [two]
    page = auth_client.get(f"/procurements/{p.id}/suppliers").get_data(as_text=True)
    assert "Angefragt für Lose" in page
    auth_client.post(f"/procurements/{p.id}/suppliers/{s.id}/edit", data={"name": "Alpha", "lot_ids": [str(one.id)]})
    assert s.lots == [one]
    db.session.add(Company(name="Beta", name_key="beta"))
    db.session.commit()
    beta = db.session.scalar(select(Company).where(Company.name_key == "beta"))
    auth_client.post(f"/procurements/{p.id}/suppliers/from-directory",
                     data={"directory-company_id": str(beta.id), "directory-lot_ids": [str(two.id)]})
    assert [x.lots for x in p.suppliers if x.name == "Beta"] == [[two]]


def test_step3_per_lot(auth_client, db):
    p = _with_lots(db)
    one, two = p.lots[0], p.lots[1]
    a, b = _supplier(db, p, "Alpha"), _supplier(db, p, "Beta", lots=[one])
    page = auth_client.get(f"/procurements/{p.id}/offers?lot=2").get_data(as_text=True)
    assert "Alpha" in page and "Beta" not in page.split('class="offers-table"')[1]
    assert f'/procurements/{p.id}/offers?lot=1' in page  # lot switcher
    resp = auth_client.post(f"/procurements/{p.id}/offers?lot=2", data={
        "rows-0-supplier_id": str(a.id), "rows-0-status": "received", "rows-0-price": "1900", "rows-0-notes": ""})
    assert resp.status_code == 302 and resp.headers["Location"].endswith("?lot=2")
    assert a.offer_for(two).price_cents == 1900_00 and a.offer_for(one) is None
    auth_client.post(f"/procurements/{p.id}/offers/award?lot=2",
                     data={"award-supplier_id": str(a.id), "award-awarded_at": "2026-12-31", "award-reason": ""})
    assert two.awarded_supplier is a and one.awarded_supplier is None
    assert auth_client.get(f"/procurements/{p.id}/offers?lot=7").status_code == 404


def test_list_shows_lot_award_state(auth_client, db, app):
    p = _with_lots(db)
    a = _supplier(db, p, "Alpha")
    svc.save_offers(p.lots[0], [(a, svc.OfferData("received", 1000_00))])
    svc.set_award(p.lots[0], a.id, None, "", app.config)
    page = auth_client.get("/?award=partial").get_data(as_text=True)
    assert "1 von 3 Losen vergeben" in page and "3 Lose" in page


def test_pdf_needs_all_lots_awarded(auth_client, db):
    p = _with_lots(db)
    assert auth_client.get(f"/procurements/{p.id}/offers/documentation.pdf").status_code == 302


# --- migration -------------------------------------------------------------------

def test_migration_moves_estimate_offers_and_award_to_lot_one(tmp_path):
    path = tmp_path / "m.db"

    class Cfg(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{path}"

    app = create_app(Cfg)
    with app.app_context():
        upgrade(revision="04351aa9097f")
        c = sqlite3.connect(path)
        c.execute("INSERT INTO company (id, name, name_key, address, contact_person, email, phone, is_active,"
                  " created_at, updated_at) VALUES (1, 'A', 'a', '', '', '', '', 1, '2026-01-01', '2026-01-01')")
        c.execute("INSERT INTO procurement (id, reference_no, title, description, cost_estimate_cents, vat_rate,"
                  " created_at, updated_at, award_reason) VALUES (1, 'VG.2026.1', 't', '', 777, 19,"
                  " '2026-01-01', '2026-01-01', 'weil')")
        c.execute("INSERT INTO supplier (id, procurement_id, company_id, name, address, contact_person, email, phone)"
                  " VALUES (5, 1, 1, 'A', '', '', '', '')")
        c.execute("INSERT INTO offer (supplier_id, status, price_cents, notes) VALUES (5, 'received', 700, '')")
        c.execute("UPDATE procurement SET awarded_supplier_id = 5, awarded_at = '2026-02-01'")
        c.commit()

        upgrade()
        assert c.execute("SELECT number, cost_estimate_cents, awarded_supplier_id, awarded_at, award_reason"
                         " FROM lot").fetchall() == [(1, 777, 5, "2026-02-01", "weil")]
        lot_id = c.execute("SELECT id FROM lot").fetchone()[0]
        assert c.execute("SELECT supplier_id, lot_id FROM supplier_lot").fetchall() == [(5, lot_id)]
        assert c.execute("SELECT lot_id FROM offer").fetchall() == [(lot_id,)]
        assert c.execute("SELECT has_lots FROM procurement").fetchone() == (0,)

        downgrade(revision="04351aa9097f")
        assert c.execute("SELECT cost_estimate_cents, awarded_supplier_id, award_reason FROM procurement"
                         ).fetchone() == (777, 5, "weil")
        assert c.execute("SELECT count(*) FROM offer").fetchone() == (1,)
        c.close()


# --- 14b: documentation PDF ---------------------------------------------------------

def _awarded_with_lots(app, db):
    p = _with_lots(db, estimates=(1000_00, 2000_00, 3000_00))
    a, b = _supplier(db, p, "Alpha"), _supplier(db, p, "Beta", lots=[p.lots[0]])
    svc.save_offers(p.lots[0], [(a, svc.OfferData("received", 950_00)), (b, svc.OfferData("received", 900_00))])
    svc.set_award(p.lots[0], a.id, date(2026, 12, 1), "Kürzere Lieferzeit", app.config)
    for lot in p.lots[1:]:
        svc.save_offers(lot, [(a, svc.OfferData("received", lot.cost_estimate_cents))])
        svc.set_award(lot, a.id, date(2026, 12, 2), "", app.config)
    return p


def test_documentation_has_a_section_per_lot(app, db, user):
    from app.routes.offers import render_documentation_html

    p = _awarded_with_lots(app, db)
    with app.test_request_context():
        html = render_documentation_html(p, exported_by=user)
    for lot in p.lots:
        assert f"Los {lot.number} – {lot.title}" in html
    assert html.count("Angebote und Preisspiegel") == 3 and html.count("Kürzere Lieferzeit") == 1
    assert "Summe der Lose" in html and "6.000,00" in html
    # Beta was only asked for lot 1: it appears once in the comparison tables.
    assert html.count("Beta") == 2  # supplier list + lot 1


def test_documentation_pdf_for_lots(app, auth_client, db):
    p = _awarded_with_lots(app, db)
    page = auth_client.get(f"/procurements/{p.id}/offers?lot=2").get_data(as_text=True)
    assert "documentation.pdf" in page
    resp = auth_client.get(f"/procurements/{p.id}/offers/documentation.pdf")
    assert resp.status_code == 200 and resp.data.startswith(b"%PDF")


def test_documentation_hint_until_all_lots_awarded(auth_client, db):
    p = _with_lots(db)
    a = _supplier(db, p, "Alpha")
    svc.save_offers(p.lots[0], [(a, svc.OfferData("received", 1000_00))])
    page = auth_client.get(f"/procurements/{p.id}/offers?lot=1").get_data(as_text=True)
    assert "documentation.pdf" not in page and "0 von 3 Losen vergeben" in page
