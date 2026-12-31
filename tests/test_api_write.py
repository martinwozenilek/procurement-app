"""Write endpoints of the JSON API (milestone 12b). The rules themselves are tested on the web
side as well; here we check that the API applies them and reports them as JSON."""

from datetime import date

import pytest

from app.models import Company, Offer, Procurement, Supplier
from app.services.tokens import create_token


@pytest.fixture
def api(db, client, user):
    _, token = create_token(user, "test")
    db.session.commit()
    headers = {"Authorization": f"Bearer {token}"}

    class Api:
        def __getattr__(self, method):
            def call(path, json=None, **kw):
                return getattr(client, method)("/api/v1" + path, headers=headers, json=json, **kw)
            return call
    return Api()


@pytest.fixture
def procurement(db, user):
    p = Procurement(reference_no="VG.2026.1", title="Laptops", cost_estimate_cents=100_000_00, created_by=user)
    db.session.add(p)
    db.session.flush()
    a, b = Supplier(procurement=p, name="Alpha GmbH"), Supplier(procurement=p, name="Beta AG")
    db.session.add_all([a, b])
    db.session.flush()
    db.session.add_all([Offer(supplier=a, status="received", price_cents=90_000_00),
                        Offer(supplier=b, status="received", price_cents=95_000_00)])
    db.session.commit()
    return p


def ids(p):
    return {s.name: s.id for s in p.suppliers}


# --- procurements -------------------------------------------------------------

def test_create_procurement(db, api, user):
    resp = api.post("/procurements", {"reference_no": " vg.2026.7a ", "title": "Beamer", "estimate_net_cents": 500_00})
    assert resp.status_code == 201
    body = resp.json
    assert body["reference_no"] == "VG.2026.7A" and body["vat_rate"] == "19.00"
    assert body["created_by"]["username"] == "anna"
    assert resp.headers["Location"].endswith(f"/api/v1/procurements/{body['id']}")


@pytest.mark.parametrize("payload, field", [
    ({"title": "x"}, "reference_no"),
    ({"reference_no": "VG.2026.1", "title": ""}, "title"),
    ({"reference_no": "XX-1", "title": "x"}, "reference_no"),
    ({"reference_no": "VG.2026.2", "title": "x", "estimate_net_cents": -1}, "estimate_net_cents"),
    ({"reference_no": "VG.2026.2", "title": "x", "estimate_net_cents": 1.5}, "estimate_net_cents"),
    ({"reference_no": "VG.2026.2", "title": "x", "estimate_net_cents": True}, "estimate_net_cents"),
    ({"reference_no": "VG.2026.2", "title": "x", "vat_rate": "101"}, "vat_rate"),
    ({"reference_no": "VG.2026.2", "title": "x", "vat_rate": "7.123"}, "vat_rate"),
    ({"reference_no": "VG.2026.2", "title": "x", "vat_rate": "abc"}, "vat_rate"),
    ({"reference_no": "VG.2026.2", "title": "x", "titel": "typo"}, "titel"),
])
def test_create_procurement_invalid(api, procurement, payload, field):
    resp = api.post("/procurements", payload)
    assert resp.status_code == 422, resp.json
    assert resp.json["error"]["code"] == "validation_failed"
    assert field in resp.json["error"]["fields"]


def test_duplicate_reference_no(api, procurement):
    resp = api.post("/procurements", {"reference_no": "vg.2026.1", "title": "x"})
    assert resp.status_code == 422
    assert resp.json["error"]["fields"]["reference_no"] == ["This reference number is already in use."]


def test_messages_are_english_for_german_user(api, procurement, user):
    assert user.language == "de"
    resp = api.post("/procurements", {"reference_no": "VG.2026.1", "title": "x"})
    assert "already in use" in resp.json["error"]["message"]


@pytest.mark.parametrize("data", ["not json", "[1, 2]"])
def test_body_must_be_json_object(client, api, data):
    resp = api.post("/procurements", None, data=data, content_type="application/json")
    assert resp.status_code == 400 and resp.json["error"]["code"] == "invalid_json"


def test_patch_procurement_only_changes_sent_fields(api, procurement):
    resp = api.patch(f"/procurements/{procurement.id}", {"title": "Notebooks", "vat_rate": 7})
    assert resp.status_code == 200
    assert resp.json["title"] == "Notebooks" and resp.json["vat_rate"] == "7.00"
    assert resp.json["reference_no"] == "VG.2026.1" and resp.json["estimate_net_cents"] == 100_000_00


def test_patch_keeps_own_reference_no(api, procurement):
    assert api.patch(f"/procurements/{procurement.id}", {"reference_no": "VG.2026.1"}).status_code == 200


def test_delete_procurement(db, api, procurement):
    assert api.delete(f"/procurements/{procurement.id}").status_code == 204
    assert db.session.get(Procurement, procurement.id) is None
    assert db.session.scalars(db.select(Supplier)).all() == []
    assert api.delete(f"/procurements/{procurement.id}").status_code == 404


# --- suppliers ----------------------------------------------------------------

def test_add_typed_supplier_reuses_company(db, api, procurement):
    other = Procurement(reference_no="VG.2026.2", title="x")
    db.session.add(other)
    db.session.commit()
    alpha_company = procurement.suppliers[0].company_id
    resp = api.post(f"/procurements/{other.id}/suppliers", {"name": "  alpha   gmbh ", "email": "a@b.de"})
    assert resp.status_code == 201
    assert resp.json["company_id"] == alpha_company and resp.json["name"] == "alpha gmbh"
    assert resp.json["offers"][0]["status"] == "pending"


def test_add_supplier_duplicate_name(api, procurement):
    resp = api.post(f"/procurements/{procurement.id}/suppliers", {"name": "ALPHA GMBH"})
    assert resp.status_code == 422 and "name" in resp.json["error"]["fields"]


def test_add_supplier_invalid_email(api, procurement):
    resp = api.post(f"/procurements/{procurement.id}/suppliers", {"name": "Neu", "email": "nope"})
    assert resp.status_code == 422 and "email" in resp.json["error"]["fields"]


def test_add_supplier_from_directory(db, api, procurement):
    c = Company(name="Gamma KG", name_key="gamma kg", email="g@g.de")
    archived = Company(name="Alt AG", name_key="alt ag", is_active=False)
    db.session.add_all([c, archived])
    db.session.commit()
    path = f"/procurements/{procurement.id}/suppliers"
    resp = api.post(path, {"company_id": c.id})
    assert resp.status_code == 201 and resp.json["email"] == "g@g.de"
    assert api.post(path, {"company_id": c.id}).json["error"]["code"] == "already_added"
    assert api.post(path, {"company_id": c.id}).status_code == 409
    assert api.post(path, {"company_id": archived.id}).status_code == 422
    assert api.post(path, {"company_id": 999}).status_code == 404
    assert api.post(path, {"company_id": c.id, "name": "x"}).status_code == 422  # not both


def test_update_supplier_snapshot_only_unless_switch(db, api, procurement):
    sid = ids(procurement)["Alpha GmbH"]
    path = f"/procurements/{procurement.id}/suppliers/{sid}"
    assert api.patch(path, {"phone": "123"}).json["phone"] == "123"
    company = db.session.get(Supplier, sid).company
    assert company.phone == ""
    assert api.patch(path, {"phone": "456", "update_company": True}).status_code == 200
    db.session.refresh(company)
    assert company.phone == "456"


def test_update_supplier_company_name_clash(db, api, procurement):
    sid = ids(procurement)["Alpha GmbH"]
    resp = api.patch(f"/procurements/{procurement.id}/suppliers/{sid}", {"name": "Beta AG x"})
    assert resp.status_code == 200
    db.session.add(Company(name="Taken", name_key="taken"))
    db.session.commit()
    resp = api.patch(f"/procurements/{procurement.id}/suppliers/{sid}", {"name": "Taken", "update_company": True})
    assert resp.status_code == 422 and "update_company" in resp.json["error"]["fields"]


def test_supplier_of_other_procurement_is_404(db, api, procurement):
    other = Procurement(reference_no="VG.2026.2", title="x")
    db.session.add(other)
    db.session.commit()
    sid = ids(procurement)["Alpha GmbH"]
    assert api.get(f"/procurements/{other.id}/suppliers/{sid}").status_code == 404
    assert api.delete(f"/procurements/{other.id}/suppliers/{sid}").status_code == 404
    assert api.put(f"/procurements/{other.id}/lots/{other.single_lot.id}/offers/{sid}", {"status": "pending"}).status_code == 404


def test_delete_awarded_supplier_removes_award(db, api, procurement):
    sid = ids(procurement)["Alpha GmbH"]
    assert api.put(f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/award", {"supplier_id": sid}).status_code == 200
    resp = api.delete(f"/procurements/{procurement.id}/suppliers/{sid}")
    assert resp.json == {"deleted": True, "award_removed": True}
    db.session.refresh(procurement)
    assert procurement.awarded_supplier_id is None and procurement.award_reason == ""


def test_list_suppliers(api, procurement):
    items = api.get(f"/procurements/{procurement.id}/suppliers").json["items"]
    assert [s["name"] for s in items] == ["Alpha GmbH", "Beta AG"]


# --- offers -------------------------------------------------------------------

def test_put_offer(db, api, procurement):
    sid = ids(procurement)["Beta AG"]
    path = f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/offers/{sid}"
    resp = api.put(path, {"status": "received", "price_net_cents": 80_000_00, "received_at": "2026-12-02", "notes": " ok "})
    assert resp.status_code == 200
    assert resp.json["offer"] == {"lot_id": procurement.single_lot.id, "lot_number": 1, "status": "received", "price_net_cents": 80_000_00, "price_gross_cents": 95_200_00,
                                  "received_at": "2026-12-02", "notes": "ok"}
    assert api.put(path, {"status": "no_offer", "price_net_cents": 5}).json["offer"]["price_net_cents"] is None
    assert api.put(path, {"status": "pending"}).json["offer"]["status"] == "pending"
    assert db.session.scalar(db.select(Offer).where(Offer.supplier_id == sid)) is None


@pytest.mark.parametrize("payload, field", [
    ({"status": "received"}, "price_net_cents"),
    ({"status": "received", "price_net_cents": -1}, "price_net_cents"),
    ({"status": "maybe"}, "status"),
    ({}, "status"),
    ({"status": "received", "price_net_cents": 1, "received_at": "02.12.2026"}, "received_at"),
])
def test_put_offer_invalid(api, procurement, payload, field):
    resp = api.put(f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/offers/{ids(procurement)['Beta AG']}", payload)
    assert resp.status_code == 422 and field in resp.json["error"]["fields"]


def test_offer_change_clears_award(db, api, procurement):
    sid = ids(procurement)["Alpha GmbH"]
    api.put(f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/award", {"supplier_id": sid})
    resp = api.put(f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/offers/{sid}", {"status": "no_offer"})
    assert resp.json["award_removed"] is True
    db.session.refresh(procurement)
    assert procurement.awarded_supplier_id is None


# --- award --------------------------------------------------------------------

def test_award_best_offer_needs_no_reason(db, api, procurement):
    sid = ids(procurement)["Alpha GmbH"]
    resp = api.put(f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/award", {"supplier_id": sid, "awarded_at": "2026-12-20"})
    assert resp.status_code == 200
    assert resp.json["award"]["supplier_id"] == sid and resp.json["award"]["awarded_at"] == "2026-12-20"
    assert resp.json["hints"] == []


def test_award_not_lowest_requires_reason(db, api, procurement):
    sid = ids(procurement)["Beta AG"]
    path = f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/award"
    resp = api.put(path, {"supplier_id": sid})
    assert resp.status_code == 422 and "reason" in resp.json["error"]["fields"]
    resp = api.put(path, {"supplier_id": sid, "reason": "Kürzere Lieferzeit"})
    assert resp.status_code == 200 and resp.json["hints"] == ["not_lowest"]
    db.session.refresh(procurement)
    assert procurement.award_reason == "Kürzere Lieferzeit" and procurement.awarded_at == date.today()


def test_award_requires_received_offer(db, api, procurement):
    sid = ids(procurement)["Beta AG"]
    api.put(f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/offers/{sid}", {"status": "no_offer"})
    resp = api.put(f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/award", {"supplier_id": sid, "reason": "x"})
    assert resp.status_code == 422 and "supplier_id" in resp.json["error"]["fields"]
    assert api.put(f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/award", {"supplier_id": 999}).status_code == 422


def test_remove_award(db, api, procurement):
    path = f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/award"
    api.put(path, {"supplier_id": ids(procurement)["Alpha GmbH"]})
    assert api.delete(path).json == {"award_removed": True}
    assert api.delete(path).json == {"award_removed": False}


# --- companies ----------------------------------------------------------------

def test_companies_crud(db, api, procurement):
    resp = api.post("/companies", {"name": "Delta  GmbH", "phone": "1"})
    assert resp.status_code == 201 and resp.json["name"] == "Delta GmbH" and resp.json["is_active"] is True
    cid = resp.json["id"]
    assert api.post("/companies", {"name": "delta gmbh"}).status_code == 422
    resp = api.patch(f"/companies/{cid}", {"is_active": False, "email": "d@d.de"})
    assert resp.json["is_active"] is False and resp.json["email"] == "d@d.de" and resp.json["phone"] == "1"
    assert api.delete(f"/companies/{cid}").status_code == 204
    assert db.session.get(Company, cid) is None


def test_company_with_suppliers_cannot_be_deleted(api, procurement):
    cid = procurement.suppliers[0].company_id
    resp = api.delete(f"/companies/{cid}")
    assert resp.status_code == 409 and resp.json["error"]["code"] == "has_suppliers"


def test_editing_company_keeps_supplier_copy(db, api, procurement):
    supplier = procurement.suppliers[0]
    api.patch(f"/companies/{supplier.company_id}", {"phone": "999"})
    db.session.refresh(supplier)
    assert supplier.phone == ""
