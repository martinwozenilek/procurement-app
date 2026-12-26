"""Milestone 9: the award on step 3."""

from datetime import date

import pytest

from app.models import Offer, Procurement, Supplier


@pytest.fixture
def procurement(db):
    p = Procurement(reference_no="V-1", title="Laptops", cost_estimate_cents=100_000)
    p.suppliers = [
        Supplier(name="Cheap", offer=Offer(status="received", price_cents=50_000)),  # unusually low
        Supplier(name="Mid", offer=Offer(status="received", price_cents=90_000)),
        Supplier(name="None", offer=Offer(status="no_offer")),
        Supplier(name="Pending"),
    ]
    db.session.add(p)
    db.session.commit()
    return p


def _s(p, name):
    return next(s for s in p.suppliers if s.name == name)


def _url(p, suffix=""):
    return f"/procurements/{p.id}/offers{suffix}"


def _award(client, p, supplier_id, on="2026-12-20", reason="Begründung"):
    # Every supplier in this fixture needs a reason (Cheap is unusually low, the others are not the lowest).
    return client.post(_url(p, "/award"), data={
        "award-supplier_id": str(supplier_id), "award-awarded_at": on, "award-reason": reason})


def test_best_offer_is_preselected(auth_client, procurement):
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    cheap = _s(procurement, "Cheap").id
    assert f'value="{cheap}" checked' in page or f'checked id="award-supplier_id' in page
    assert "Noch kein Zuschlag" in page


def test_only_received_offers_are_options(auth_client, procurement):
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    for name in ("None", "Pending"):
        assert f'value="{_s(procurement, name).id}"' not in page.split('id="award"')[1]


def test_award_saves(auth_client, db, procurement):
    mid = _s(procurement, "Mid")
    resp = _award(auth_client, procurement, mid.id)
    assert resp.status_code == 302
    assert procurement.awarded_supplier_id == mid.id
    assert procurement.awarded_at == date(2026, 12, 20)
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert "nicht an das niedrigste Angebot" in page  # hint only, still saved


def test_award_flagged_offer_shows_hint(auth_client, procurement):
    _award(auth_client, procurement, _s(procurement, "Cheap").id)
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert "als ungewöhnlich niedrig markiert" in page


def test_award_date_defaults_to_today(auth_client, procurement):
    _award(auth_client, procurement, _s(procurement, "Mid").id, on="")
    assert procurement.awarded_at == date.today()


@pytest.mark.parametrize("name", ["None", "Pending"])
def test_cannot_award_without_received_offer(auth_client, procurement, name):
    _award(auth_client, procurement, _s(procurement, name).id)
    assert procurement.awarded_supplier_id is None


def test_cannot_award_supplier_of_other_procurement(auth_client, db, procurement):
    other = Procurement(reference_no="V-2", title="x", cost_estimate_cents=0,
                        suppliers=[Supplier(name="X", offer=Offer(status="received", price_cents=1))])
    db.session.add(other)
    db.session.commit()
    _award(auth_client, procurement, other.suppliers[0].id)
    assert procurement.awarded_supplier_id is None


def test_remove_award(auth_client, procurement):
    _award(auth_client, procurement, _s(procurement, "Mid").id)
    _award(auth_client, procurement, "")
    assert procurement.awarded_supplier_id is None and procurement.awarded_at is None


def test_status_change_clears_award(auth_client, db, procurement):
    mid = _s(procurement, "Mid")
    _award(auth_client, procurement, mid.id)
    data = {}
    for i, s in enumerate(sorted(procurement.suppliers, key=lambda s: s.name.lower())):
        status = s.offer.status if s.offer else "pending"
        if s is mid:
            status = "no_offer"
        data |= {f"rows-{i}-supplier_id": s.id, f"rows-{i}-status": status,
                 f"rows-{i}-price": "500,00" if status == "received" and s.name == "Cheap" else ""}
    resp = auth_client.post(_url(procurement), data=data, follow_redirects=True)
    assert "wurde entfernt" in resp.get_data(as_text=True)
    db.session.expire_all()
    assert procurement.awarded_supplier_id is None


def test_deleting_awarded_supplier_clears_award(auth_client, db, procurement):
    mid = _s(procurement, "Mid")
    _award(auth_client, procurement, mid.id)
    auth_client.post(f"/procurements/{procurement.id}/suppliers/{mid.id}/delete")
    db.session.expire_all()
    assert procurement.awarded_supplier_id is None


def test_deleting_procurement_with_award(auth_client, db, procurement):
    _award(auth_client, procurement, _s(procurement, "Mid").id)
    auth_client.post(f"/procurements/{procurement.id}/delete")
    db.session.expire_all()
    assert db.session.query(Procurement).count() == 0


def test_list_shows_award(auth_client, procurement):
    _award(auth_client, procurement, _s(procurement, "Mid").id)
    page = auth_client.get("/?award=awarded").get_data(as_text=True)  # hidden by the default filter
    assert ">Mid</a>" in page


def test_awarded_badge_on_steps_2_and_3(auth_client, procurement):
    _award(auth_client, procurement, _s(procurement, "Mid").id)
    for url in (_url(procurement), f"/procurements/{procurement.id}/suppliers"):
        assert "badge-awarded" in auth_client.get(url).get_data(as_text=True)
