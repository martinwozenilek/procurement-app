"""Milestone 4: add, edit and delete suppliers (step 2)."""

import pytest
from sqlalchemy import select

from app.models import Offer, Procurement, Supplier


@pytest.fixture
def procurement(db):
    p = Procurement(reference_no="V-1", title="Laptops", cost_estimate_cents=100_000)
    db.session.add(p)
    db.session.commit()
    return p


def _supplier(db, procurement, name="Müller GmbH", **kw):
    s = Supplier(procurement=procurement, name=name, **kw)
    db.session.add(s)
    db.session.commit()
    return s


def _suppliers(db, procurement):
    return db.session.scalars(select(Supplier).where(Supplier.procurement_id == procurement.id)).all()


def _url(p, suffix=""):
    return f"/procurements/{p.id}/suppliers{suffix}"


# --- list --------------------------------------------------------------------------


def test_empty_list(auth_client, procurement):
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert "Noch keine Lieferanten" in page
    assert "Lieferant hinzufügen" in page


def test_list_shows_suppliers_and_offer_status(auth_client, db, procurement):
    a = _supplier(db, procurement, "Alpha", email="info@alpha.de", phone="0711 123")
    b = _supplier(db, procurement, "beta")
    c = _supplier(db, procurement, "Gamma")
    db.session.add_all([
        Offer(supplier=a, status="received", price_cents=1),
        Offer(supplier=b, status="no_offer"),
    ])
    db.session.commit()
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert page.index("Alpha") < page.index("beta") < page.index("Gamma")  # case-insensitive order
    assert 'href="mailto:info@alpha.de"' in page
    assert 'href="tel:0711123"' in page
    assert "Eingegangen" in page and "Kein Angebot" in page and "Ausstehend" in page
    assert c.name in page


def test_list_only_shows_own_suppliers(auth_client, db, procurement):
    other = Procurement(reference_no="V-2", title="Other", cost_estimate_cents=0)
    db.session.add(other)
    _supplier(db, other, "Fremdfirma")
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    # It is offered in the directory picker, but not listed as a supplier of this procurement.
    assert "<strong>Fremdfirma</strong>" not in page
    assert ">Fremdfirma</option>" in page


def test_missing_procurement(auth_client):
    assert auth_client.get("/procurements/999/suppliers").status_code == 404


# --- add -----------------------------------------------------------------------------


def test_add(auth_client, db, procurement):
    resp = auth_client.post(_url(procurement), data={
        "name": "  Müller GmbH ", "contact_person": "Frau Müller", "email": " info@mueller.de ",
        "phone": "0711 4711", "address": "Hauptstr. 1\n70173 Stuttgart",
    })
    assert resp.status_code == 302
    assert resp.headers["Location"] == _url(procurement)
    (s,) = _suppliers(db, procurement)
    assert (s.name, s.email, s.contact_person) == ("Müller GmbH", "info@mueller.de", "Frau Müller")
    assert s.address == "Hauptstr. 1\n70173 Stuttgart"
    assert s.company.name == "Müller GmbH" and s.company.email == "info@mueller.de"
    assert s.company.external_source is None and s.company.external_id is None
    assert "Lieferant Müller GmbH hinzugefügt." in auth_client.get(_url(procurement)).get_data(as_text=True)


def test_add_only_name_required(auth_client, db, procurement):
    auth_client.post(_url(procurement), data={"name": "X"})
    (s,) = _suppliers(db, procurement)
    assert (s.email, s.phone, s.address) == ("", "", "")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"name": ""}, "Dieses Feld wird benötigt."),
        ({"name": "   "}, "Dieses Feld wird benötigt."),
        ({"name": "X", "email": "kein-email"}, "Keine gültige E-Mail-Adresse."),
        ({"name": "X", "email": "a@b"}, "Keine gültige E-Mail-Adresse."),
    ],
)
def test_add_validation(auth_client, db, procurement, data, message):
    resp = auth_client.post(_url(procurement), data=data)
    assert resp.status_code == 200
    assert message in resp.get_data(as_text=True)
    assert _suppliers(db, procurement) == []


@pytest.mark.parametrize("name", ["Müller GmbH", "müller gmbh", " MÜLLER GMBH "])
def test_add_duplicate_name(auth_client, db, procurement, name):
    _supplier(db, procurement, "Müller GmbH")
    resp = auth_client.post(_url(procurement), data={"name": name})
    assert "Diese Vergabe hat bereits einen Lieferanten mit diesem Namen." in resp.get_data(as_text=True)
    assert len(_suppliers(db, procurement)) == 1


def test_same_name_in_other_procurement_is_fine(auth_client, db, procurement):
    other = Procurement(reference_no="V-2", title="Other", cost_estimate_cents=0)
    db.session.add(other)
    _supplier(db, other, "Müller GmbH")
    auth_client.post(_url(procurement), data={"name": "Müller GmbH"})
    assert len(_suppliers(db, procurement)) == 1


# --- edit ----------------------------------------------------------------------------


def test_edit_form_prefilled(auth_client, db, procurement):
    s = _supplier(db, procurement, email="a@b.de")
    page = auth_client.get(_url(procurement, f"/{s.id}/edit")).get_data(as_text=True)
    assert 'value="Müller GmbH"' in page and 'value="a@b.de"' in page


def test_edit(auth_client, db, procurement):
    s = _supplier(db, procurement)
    resp = auth_client.post(_url(procurement, f"/{s.id}/edit"), data={"name": "Müller AG", "phone": "1"})
    assert resp.headers["Location"] == _url(procurement)
    db.session.refresh(s)
    assert (s.name, s.phone) == ("Müller AG", "1")


def test_edit_keep_own_name_and_change_case(auth_client, db, procurement):
    s = _supplier(db, procurement)
    auth_client.post(_url(procurement, f"/{s.id}/edit"), data={"name": "MÜLLER GmbH"})
    db.session.refresh(s)
    assert s.name == "MÜLLER GmbH"


def test_edit_to_existing_name(auth_client, db, procurement):
    _supplier(db, procurement, "A")
    b = _supplier(db, procurement, "B")
    resp = auth_client.post(_url(procurement, f"/{b.id}/edit"), data={"name": "a"})
    assert "bereits einen Lieferanten" in resp.get_data(as_text=True)
    db.session.refresh(b)
    assert b.name == "B"


def test_edit_keeps_company_and_external_fields(auth_client, db, procurement):
    s = _supplier(db, procurement)
    s.company.external_source, s.company.external_id = "glpi", "42"
    db.session.commit()
    auth_client.post(_url(procurement, f"/{s.id}/edit"), data={"name": "Neu"})
    db.session.refresh(s)
    db.session.refresh(s.company)
    assert s.name == "Neu"
    # Without the switch, only this procurement's copy changes.
    assert (s.company.name, s.company.external_source, s.company.external_id) == ("Müller GmbH", "glpi", "42")


def test_supplier_of_other_procurement_is_404(auth_client, db, procurement):
    other = Procurement(reference_no="V-2", title="Other", cost_estimate_cents=0)
    db.session.add(other)
    s = _supplier(db, other)
    assert auth_client.get(_url(procurement, f"/{s.id}/edit")).status_code == 404
    assert auth_client.post(_url(procurement, f"/{s.id}/delete")).status_code == 404
    assert len(_suppliers(db, other)) == 1


# --- delete --------------------------------------------------------------------------


def test_delete_with_offer(auth_client, db, procurement):
    s = _supplier(db, procurement)
    db.session.add(Offer(supplier=s, status="received", price_cents=5))
    db.session.commit()
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert "Sein Angebot wird ebenfalls gel\\u00f6scht." in page  # confirm text (JSON-escaped) mentions the offer
    resp = auth_client.post(_url(procurement, f"/{s.id}/delete"))
    assert resp.headers["Location"] == _url(procurement)
    assert _suppliers(db, procurement) == []
    assert db.session.query(Offer).count() == 0


def test_delete_requires_post(auth_client, db, procurement):
    s = _supplier(db, procurement)
    assert auth_client.get(_url(procurement, f"/{s.id}/delete")).status_code == 405


def test_delete_missing(auth_client, procurement):
    assert auth_client.post(_url(procurement, "/999/delete")).status_code == 404


# --- save and continue ------------------------------------------------------------------


def test_save_and_continue_button(auth_client, procurement):
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert 'form="add-supplier-form" name="action" value="continue"' in page
    assert "Speichern und weiter" in page


def test_save_and_continue_with_empty_form_only_moves_on(auth_client, db, procurement):
    resp = auth_client.post(_url(procurement), data={"name": " ", "action": "continue"})
    assert resp.status_code == 302
    assert resp.headers["Location"] == f"/procurements/{procurement.id}/offers"
    assert _suppliers(db, procurement) == []


def test_save_and_continue_adds_typed_supplier(auth_client, db, procurement):
    resp = auth_client.post(_url(procurement), data={"name": "Neu GmbH", "action": "continue"})
    assert resp.headers["Location"] == f"/procurements/{procurement.id}/offers"
    assert [s.name for s in _suppliers(db, procurement)] == ["Neu GmbH"]


def test_save_and_continue_stays_on_invalid_input(auth_client, db, procurement):
    resp = auth_client.post(_url(procurement), data={"name": "", "email": "x@y.de", "action": "continue"})
    assert resp.status_code == 200
    assert "Dieses Feld wird benötigt." in resp.get_data(as_text=True)
    assert _suppliers(db, procurement) == []


# --- fewer than three suppliers -------------------------------------------------------


@pytest.mark.parametrize(("count", "shown"), [(0, False), (1, True), (2, True), (3, False)])
def test_min_suppliers_hint(auth_client, db, procurement, count, shown):
    for i in range(count):
        _supplier(db, procurement, f"S{i}")
    for url in (_url(procurement), f"/procurements/{procurement.id}/offers"):
        page = auth_client.get(url).get_data(as_text=True)
        assert ("§ 12 Abs. 2 UVgO" in page) is shown, (url, count)


def test_min_suppliers_from_config(app, auth_client, db, procurement):
    app.config["MIN_SUPPLIERS"] = 5
    for i in range(4):
        _supplier(db, procurement, f"S{i}")
    assert "Erst 4 von mindestens 5" in auth_client.get(_url(procurement)).get_data(as_text=True)
