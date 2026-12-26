"""Milestone 9: the supplier directory (Company), step 2 integration and the overview pages."""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import Company, Offer, Procurement, Supplier
from app.services.directory import find_or_create_company, normalise_name


@pytest.fixture
def procurement(db):
    p = Procurement(reference_no="V-1", title="Laptops", cost_estimate_cents=100_000)
    db.session.add(p)
    db.session.commit()
    return p


def _procurement(db, ref, **kw):
    p = Procurement(reference_no=ref, title=f"Title {ref}", cost_estimate_cents=0, **kw)
    db.session.add(p)
    db.session.commit()
    return p


def _supplier(db, procurement, name, status=None, price=None):
    s = Supplier(procurement=procurement, name=name)
    if status:
        s.offer = Offer(status=status, price_cents=price)
    db.session.add(s)
    db.session.commit()
    return s


def _award(db, procurement, supplier, on=date(2026, 12, 1)):
    procurement.awarded_supplier = supplier
    procurement.awarded_at = on
    db.session.commit()


# --- service ------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["Müller GmbH", "  müller   gmbh ", "MÜLLER GMBH"])
def test_normalise_name(name):
    assert normalise_name(name) == "müller gmbh"


def test_find_or_create_reuses_existing_unchanged(db):
    a = find_or_create_company(db.session, "Müller GmbH", email="a@m.de")
    db.session.commit()
    b = find_or_create_company(db.session, " müller  gmbh", email="other@m.de")
    assert a is b and b.email == "a@m.de"


def test_new_supplier_is_linked_to_company_automatically(db, procurement):
    s = _supplier(db, procurement, "Alpha")
    assert s.company.name == "Alpha" and s.company.name_key == "alpha"


def test_company_name_key_is_unique(db):
    db.session.add_all([Company(name="A", name_key="a"), Company(name="a", name_key="a")])
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_company_with_suppliers_cannot_be_deleted_in_db(db, procurement):
    s = _supplier(db, procurement, "Alpha")
    with pytest.raises(IntegrityError):
        db.session.execute(Company.__table__.delete().where(Company.id == s.company_id))


# --- step 2 ---------------------------------------------------------------------------


def test_manual_add_reuses_company_by_name(auth_client, db, procurement):
    other = _procurement(db, "V-2")
    first = _supplier(db, other, "Müller GmbH")
    first.company.email = "dir@mueller.de"
    db.session.commit()
    auth_client.post(f"/procurements/{procurement.id}/suppliers",
                     data={"name": "müller gmbh", "email": "new@mueller.de"})
    (s,) = procurement.suppliers
    assert s.company_id == first.company_id
    assert s.email == "new@mueller.de"  # the snapshot keeps what was typed
    assert s.company.email == "dir@mueller.de"  # the directory is not changed
    assert db.session.query(Company).count() == 1


def test_pick_from_directory_copies_details(auth_client, db, procurement):
    other = _procurement(db, "V-2")
    c = _supplier(db, other, "Alpha").company
    c.email, c.address = "info@alpha.de", "Weg 1"
    db.session.commit()
    resp = auth_client.post(f"/procurements/{procurement.id}/suppliers/from-directory",
                            data={"directory-company_id": c.id})
    assert resp.status_code == 302
    (s,) = procurement.suppliers
    assert (s.company_id, s.name, s.email, s.address) == (c.id, "Alpha", "info@alpha.de", "Weg 1")


def test_picker_excludes_taken_and_archived(auth_client, db, procurement):
    other = _procurement(db, "V-2")
    _supplier(db, other, "Taken")
    _supplier(db, procurement, "Taken")
    _supplier(db, other, "Archived").company.is_active = False
    _supplier(db, other, "Offered")
    db.session.commit()
    page = auth_client.get(f"/procurements/{procurement.id}/suppliers").get_data(as_text=True)
    assert ">Offered</option>" in page
    assert ">Taken</option>" not in page and ">Archived</option>" not in page


def test_pick_company_already_in_procurement_is_rejected(auth_client, db, procurement):
    s = _supplier(db, procurement, "Alpha")
    resp = auth_client.post(f"/procurements/{procurement.id}/suppliers/from-directory",
                            data={"directory-company_id": s.company_id}, follow_redirects=True)
    assert "Lieferantenverzeichnis" in resp.get_data(as_text=True)
    assert len(procurement.suppliers) == 1


def test_no_picker_when_directory_has_nothing_to_offer(auth_client, procurement):
    page = auth_client.get(f"/procurements/{procurement.id}/suppliers").get_data(as_text=True)
    assert "from-directory" not in page


def test_edit_with_switch_updates_directory(auth_client, db, procurement):
    s = _supplier(db, procurement, "Alpha")
    auth_client.post(f"/procurements/{procurement.id}/suppliers/{s.id}/edit",
                     data={"name": "Alpha AG", "email": "x@alpha.de", "update_company": "y"})
    db.session.refresh(s.company)
    assert (s.company.name, s.company.name_key, s.company.email) == ("Alpha AG", "alpha ag", "x@alpha.de")


def test_edit_with_switch_rejects_name_of_other_company(auth_client, db, procurement):
    other = _procurement(db, "V-2")
    _supplier(db, other, "Beta")
    s = _supplier(db, procurement, "Alpha")
    resp = auth_client.post(f"/procurements/{procurement.id}/suppliers/{s.id}/edit",
                            data={"name": "beta", "update_company": "y"})
    assert "bereits einen Lieferanten mit diesem Namen" in resp.get_data(as_text=True)
    db.session.refresh(s)
    assert s.name == "Alpha"


# --- overview -----------------------------------------------------------------------


@pytest.fixture
def history(db):
    """Alpha won two procurements, Beta one, Gamma none (but took part)."""
    p1, p2, p3 = _procurement(db, "V-1"), _procurement(db, "V-2"), _procurement(db, "V-3")
    a1 = _supplier(db, p1, "Alpha", "received", 1000)
    _supplier(db, p1, "Gamma", "received", 900)
    a2 = _supplier(db, p2, "Alpha", "received", 2000)
    b3 = _supplier(db, p3, "Beta", "received", 500)
    _supplier(db, p3, "Alpha", "received", 600)
    _award(db, p1, a1, date(2026, 11, 1))
    _award(db, p2, a2, date(2026, 12, 2))
    _award(db, p3, b3, date(2026, 10, 3))
    return {c.name: c for c in db.session.scalars(select(Company))}


def test_overview_counts_and_sorting(auth_client, history):
    page = auth_client.get("/companies").get_data(as_text=True)
    assert page.index("Alpha") < page.index("Beta") < page.index("Gamma")  # most awards first
    assert "30,00\xa0€" in page  # Alpha: 10 € + 20 €
    assert "02.12.2026" in page  # Alpha's last award


def test_overview_sort_by_name_and_search(auth_client, history):
    page = auth_client.get("/companies?sort=name&q=MM").get_data(as_text=True)
    assert "Gamma" in page and "Alpha</strong>" not in page


def test_overview_search_escapes_wildcards(auth_client, history):
    page = auth_client.get("/companies?q=%25").get_data(as_text=True)
    assert "Alpha</strong>" not in page


def test_overview_hides_archived_by_default(auth_client, db, history):
    history["Gamma"].is_active = False
    db.session.commit()
    assert "Gamma" not in auth_client.get("/companies").get_data(as_text=True)
    assert "Gamma" in auth_client.get("/companies?status=archived").get_data(as_text=True)
    assert "Alpha" not in auth_client.get("/companies?status=archived").get_data(as_text=True)


def test_detail_lists_won_and_other_procurements(auth_client, history):
    page = auth_client.get(f"/companies/{history['Alpha'].id}").get_data(as_text=True)
    won, other = page.split("Weitere Vergaben")
    assert "V-1" in won and "V-2" in won and "V-3" not in won
    assert "V-2" not in other and "V-3" in other
    assert "11,90\xa0€" in won  # 10 € net + 19 % VAT
    assert "2 von 3 Vergaben gewonnen" in page


def test_detail_unknown_company(auth_client):
    assert auth_client.get("/companies/999").status_code == 404


def test_edit_company_does_not_change_snapshots(auth_client, db, history):
    alpha = history["Alpha"]
    resp = auth_client.post(f"/companies/{alpha.id}/edit", data={"name": "Alpha AG", "email": "a@a.de"})
    assert resp.status_code == 302
    assert alpha.name == "Alpha AG" and alpha.name_key == "alpha ag"
    assert {s.name for s in alpha.suppliers} == {"Alpha"}


def test_edit_company_rejects_duplicate_name(auth_client, history):
    resp = auth_client.post(f"/companies/{history['Alpha'].id}/edit", data={"name": " beta "})
    assert "bereits einen Lieferanten mit diesem Namen" in resp.get_data(as_text=True)


def test_archive_and_reactivate(auth_client, db, history):
    gamma = history["Gamma"]
    auth_client.post(f"/companies/{gamma.id}/archive", data={"active": "0"})
    assert gamma.is_active is False
    auth_client.post(f"/companies/{gamma.id}/archive", data={"active": "1"})
    assert gamma.is_active is True


def test_delete_only_unused_company(auth_client, db, history):
    alpha = history["Alpha"]
    auth_client.post(f"/companies/{alpha.id}/delete")
    assert db.session.get(Company, alpha.id) is not None
    unused = Company(name="Unused", name_key="unused")
    db.session.add(unused)
    db.session.commit()
    auth_client.post(f"/companies/{unused.id}/delete")
    assert db.session.get(Company, unused.id) is None


def test_deleting_procurement_keeps_company(auth_client, db, history):
    p = db.session.scalar(select(Procurement).where(Procurement.reference_no == "V-2"))
    auth_client.post(f"/procurements/{p.id}/delete")
    db.session.expire_all()
    assert db.session.get(Company, history["Alpha"].id) is not None


def test_pages_require_login(client, history):
    for url in ("/companies", f"/companies/{history['Alpha'].id}", f"/companies/{history['Alpha'].id}/edit"):
        assert client.get(url).status_code == 302


def test_header_link(auth_client):
    assert 'href="/companies"' in auth_client.get("/").get_data(as_text=True)


# --- new directory entry ----------------------------------------------------------------


def test_new_company_page(auth_client):
    page = auth_client.get("/companies/new").get_data(as_text=True)
    assert "Neuer Lieferant" in page and "Archivieren" not in page
    assert 'href="/companies/new"' in auth_client.get("/companies").get_data(as_text=True)


def test_create_company(auth_client, db):
    resp = auth_client.post("/companies/new", data={
        "name": "  Neue   Firma GmbH ", "email": "info@neu.de", "address": "Weg 2",
    })
    c = db.session.scalar(select(Company))
    assert resp.status_code == 302 and resp.headers["Location"] == f"/companies/{c.id}"
    assert (c.name, c.name_key, c.email, c.address, c.is_active) == (
        "Neue Firma GmbH", "neue firma gmbh", "info@neu.de", "Weg 2", True)
    assert c.suppliers == []


def test_create_company_rejects_duplicate_and_invalid(auth_client, db):
    db.session.add(Company(name="Alpha", name_key="alpha"))
    db.session.commit()
    page = auth_client.post("/companies/new", data={"name": "ALPHA"}).get_data(as_text=True)
    assert "bereits einen Lieferanten mit diesem Namen" in page
    page = auth_client.post("/companies/new", data={"name": "", "email": "x"}).get_data(as_text=True)
    assert "keine gültige E-Mail" in page.lower() or "E-Mail" in page
    assert db.session.query(Company).count() == 1


def test_new_company_is_offered_on_step_2(auth_client, db, procurement):
    auth_client.post("/companies/new", data={"name": "Frisch AG"})
    page = auth_client.get(f"/procurements/{procurement.id}/suppliers").get_data(as_text=True)
    assert ">Frisch AG</option>" in page


def test_new_company_requires_login(client):
    assert client.get("/companies/new").status_code == 302
