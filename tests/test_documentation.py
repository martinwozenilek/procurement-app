"""Award reason and the procurement documentation PDF."""

from datetime import date

import pytest

from app.models import Offer, Procurement, Supplier


@pytest.fixture
def procurement(db, user):
    p = Procurement(reference_no="VG.2026.7", title="Laptops", description="50 Stück",
                    cost_estimate_cents=100_000, created_by_id=user.id)
    p.suppliers = [
        Supplier(name="Cheap", email="c@c.de", offer=Offer(status="received", price_cents=50_000)),  # unusually low
        Supplier(name="Mid", address="Weg 1\n12345 Ort", offer=Offer(status="received", price_cents=90_000)),
        Supplier(name="Later", offer=Offer(status="received", price_cents=95_000)),
        Supplier(name="Silent"),
    ]
    db.session.add(p)
    db.session.commit()
    return p


def _s(p, name):
    return next(s for s in p.suppliers if s.name == name)


def _award(client, p, name, reason=""):
    return client.post(f"/procurements/{p.id}/offers/award", data={
        "award-supplier_id": str(_s(p, name).id), "award-awarded_at": "2026-12-20", "award-reason": reason})


# --- reason ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["Mid", "Cheap"])  # not the lowest / unusually low
def test_reason_required(auth_client, procurement, name):
    resp = _award(auth_client, procurement, name)
    assert procurement.awarded_supplier_id is None
    page = auth_client.get(resp.headers["Location"]).get_data(as_text=True)
    assert "Bitte eine Begründung angeben" in page


def test_reason_saved(auth_client, procurement):
    _award(auth_client, procurement, "Mid", reason="  Cheap nach Aufklärung ausgeschlossen. ")
    assert procurement.awarded_supplier_id == _s(procurement, "Mid").id
    assert procurement.award_reason == "Cheap nach Aufklärung ausgeschlossen."
    page = auth_client.get(f"/procurements/{procurement.id}/offers").get_data(as_text=True)
    assert "Cheap nach Aufklärung ausgeschlossen." in page  # pre-filled again


def test_reason_optional_for_unflagged_lowest_offer(auth_client, db, procurement):
    db.session.delete(_s(procurement, "Cheap"))
    db.session.commit()
    _award(auth_client, procurement, "Mid")
    assert procurement.awarded_supplier_id == _s(procurement, "Mid").id


def test_removing_award_clears_reason(auth_client, procurement):
    _award(auth_client, procurement, "Mid", reason="x")
    auth_client.post(f"/procurements/{procurement.id}/offers/award", data={"award-supplier_id": ""})
    assert procurement.award_reason == ""


# --- PDF ------------------------------------------------------------------------------


def test_pdf_only_after_award(auth_client, procurement):
    resp = auth_client.get(f"/procurements/{procurement.id}/offers/documentation.pdf")
    assert resp.status_code == 302
    page = auth_client.get(f"/procurements/{procurement.id}/offers").get_data(as_text=True)
    assert "documentation.pdf" not in page


def test_pdf_download(auth_client, procurement):
    _award(auth_client, procurement, "Mid", reason="Begründung")
    page = auth_client.get(f"/procurements/{procurement.id}/offers").get_data(as_text=True)
    assert "documentation.pdf" in page
    resp = auth_client.get(f"/procurements/{procurement.id}/offers/documentation.pdf")
    assert resp.status_code == 200
    assert resp.headers["Content-Type"] == "application/pdf"
    assert resp.data.startswith(b"%PDF")
    assert 'filename="VG.2026.7.pdf"' in resp.headers["Content-Disposition"]
    assert "Vergabedokumentation%20VG.2026.7.pdf" in resp.headers["Content-Disposition"]


def test_pdf_requires_login(client, procurement):
    assert client.get(f"/procurements/{procurement.id}/offers/documentation.pdf").status_code == 302


def test_documentation_content(app, auth_client, procurement):
    from flask_login import login_user

    from app.routes.offers import render_documentation_html

    app.config["ORGANISATION_NAME"] = "Landkreis Muster – Schul-IT"
    _award(auth_client, procurement, "Mid", reason="Cheap ausgeschlossen.")
    with app.test_request_context():
        login_user(procurement.created_by)
        html = render_documentation_html(procurement)
    assert "Landkreis Muster – Schul-IT" in html
    assert "Verhandlungsvergabe ohne Teilnahmewettbewerb (§ 12 Abs. 2 UVgO)" in html
    assert "Vergabedokumentation" in html and "VG.2026.7 – Laptops" in html
    # every supplier that was asked, including the one that never answered
    for name in ("Cheap", "Mid", "Later", "Silent"):
        assert name in html
    assert "Weg 1\n12345 Ort" in html and "c@c.de" in html
    assert "Zur Angebotsabgabe aufgeforderte Lieferanten (4)" in html
    assert "900,00\xa0€" in html and "1.071,00\xa0€" in html  # awarded net and gross (19 %)
    assert "20.12.2026" in html
    assert "Der Zuschlag geht nicht an das niedrigste Angebot." in html
    assert "Cheap ausgeschlossen." in html
    assert "Ort, Datum" in html and "Unterschrift" in html
    assert "im Auftrag Anna Admin" in html  # the user who exports it, on behalf of the board


def test_documentation_without_letterhead(app, auth_client, procurement):
    from flask_login import login_user

    from app.routes.offers import render_documentation_html

    _award(auth_client, procurement, "Later", reason="x")
    with app.test_request_context():
        login_user(procurement.created_by)
        html = render_documentation_html(procurement)
    assert 'class="letterhead"' not in html


def test_pdf_button_next_to_save_award(auth_client, procurement):
    import re

    page = auth_client.get(f"/procurements/{procurement.id}/offers").get_data(as_text=True)
    assert "documentation.pdf" not in page  # no award yet: no button
    _award(auth_client, procurement, "Mid", reason="Better service")
    page = auth_client.get(f"/procurements/{procurement.id}/offers").get_data(as_text=True)
    actions = re.search(r'<div class="form-actions">(.*?)</div>', page[page.index('id="award"'):], re.S).group(1)
    assert actions.index("Zuschlag speichern") < actions.index("documentation.pdf")
    assert page.count("documentation.pdf") == 1
