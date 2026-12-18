"""Milestone 5: offer entry and the comparison page (step 3)."""

import re
from datetime import date

import pytest
from sqlalchemy import select

from app.models import Offer, Procurement, Supplier


@pytest.fixture
def procurement(db):
    p = Procurement(reference_no="V-1", title="Laptops", cost_estimate_cents=100_000_00)
    db.session.add(p)
    db.session.commit()
    return p


def _suppliers(db, procurement, *names):
    result = [Supplier(procurement=procurement, name=n) for n in names]
    db.session.add_all(result)
    db.session.commit()
    return result


def _offer(db, supplier, status="received", price=None, **kw):
    o = Offer(supplier=supplier, status=status, price_cents=price, **kw)
    db.session.add(o)
    db.session.commit()
    return o


def _url(p):
    return f"/procurements/{p.id}/offers"


def _rows(page):
    """Map supplier name -> the row's HTML."""
    rows = {}
    for tr in re.findall(r"<tr class=\"[^\"]*\" data-offer-row>.*?</tr>", page, re.S):
        name = re.search(r"<strong>(.*?)</strong>", tr).group(1)
        rows[name] = tr
    return rows


def _form_data(page):
    """The table's current form values, as the browser would post them."""
    data = {}
    for name, value in re.findall(r'<input[^>]*name="(rows-\d+-[a-z_]+)"[^>]*value="([^"]*)"', page):
        data[name] = value
    for name, value in re.findall(r'<input[^>]*value="([^"]*)"[^>]*name="(rows-\d+-[a-z_]+)"', page):
        data[value] = name
    for name, body in re.findall(r'<select[^>]*name="(rows-\d+-status)"[^>]*>(.*?)</select>', page, re.S):
        data[name] = re.search(r'<option selected value="([^"]*)"', body).group(1)
    return data


def _index_of(data, supplier):
    for key, value in data.items():
        if key.endswith("-supplier_id") and value == str(supplier.id):
            return key.split("-")[1]
    raise KeyError(supplier.name)


def _post(client, p, page, _suppliers_by_name, **changes):
    """Post the table with some rows changed: changes = {name: {"status": ..., "price": ...}}."""
    data = _form_data(page)
    for name, fields in changes.items():
        i = _index_of(data, _suppliers_by_name[name])
        for field, value in fields.items():
            data[f"rows-{i}-{field}"] = value
    return client.post(_url(p), data=data)


# --- page ---------------------------------------------------------------------------


def test_no_suppliers(auth_client, procurement):
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert "noch keine Lieferanten" in page
    assert f'href="/procurements/{procurement.id}/suppliers" role="button"' in page
    assert "offers-table" not in page


def test_no_offers_yet(auth_client, db, procurement):
    _suppliers(db, procurement, "A", "B")
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert "Noch keine Angebote eingegangen." in page
    assert "0 / 0 / 2" in page
    assert "offers-table" in page


def test_comparison_table(auth_client, db, procurement):
    a, b, c, d, e = _suppliers(db, procurement, "Alpha", "Beta", "Gamma", "Delta", "Epsilon")
    _offer(db, a, price=95_000_00)
    _offer(db, b, price=70_000_00)  # best, 26.3 % below Alpha, 30 % below estimate
    _offer(db, c, price=115_000_00)
    _offer(db, d, "no_offer")
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    rows = _rows(page)
    assert list(rows) == ["Beta", "Alpha", "Gamma", "Delta", "Epsilon"]  # ranked, then no offer, then pending

    beta = rows["Beta"]
    assert "row-best" in beta and "★" in beta
    assert "83.300,00\xa0€" in beta                # gross 70.000 * 1.19
    assert "-30.000,00\xa0€" in beta and "-30\xa0%" in beta
    assert "delta-green" in beta
    assert "Ungewöhnlich niedrig" in beta
    assert "26,3\xa0% unter dem nächsthöheren Angebot (95.000,00\xa0€)" in beta
    assert "30\xa0% unter der Kostenschätzung (100.000,00\xa0€)" in beta

    assert "delta-green" in rows["Alpha"] and "+35,7\xa0%" in rows["Alpha"]   # Δ to best
    assert "delta-red" in rows["Gamma"] and "+15\xa0%" in rows["Gamma"]
    assert "Ungewöhnlich niedrig" not in rows["Alpha"]
    for name in ("Delta", "Epsilon"):
        assert "row-muted" in rows[name] and "€" not in rows[name]

    # summary
    assert "3 / 1 / 1" in page
    assert "70.000,00\xa0€" in page and "★ Beta" in page
    assert "30.000,00\xa0€" in page  # savings


def test_tied_best_are_both_marked(auth_client, db, procurement):
    a, b = _suppliers(db, procurement, "A", "B")
    _offer(db, a, price=500)
    _offer(db, b, price=500)
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert all("row-best" in r for r in _rows(page).values())
    assert "★ A, B" in page


def test_estimate_zero(auth_client, db, procurement):
    procurement.cost_estimate_cents = 0
    a, = _suppliers(db, procurement, "A")
    _offer(db, a, price=500)
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert "delta-" not in _rows(page)["A"]


def test_legend_uses_config_thresholds(app, auth_client, db, procurement):
    _suppliers(db, procurement, "A")
    app.config["UNUSUALLY_LOW_VS_NEXT_PCT"] = 15
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert "mindestens 15\xa0% unter dem nächsthöheren Angebot" in page


def test_english(auth_client, db, user, procurement):
    from flask_babel import refresh

    user.language = "en"
    db.session.commit()
    refresh()
    a, b = _suppliers(db, procurement, "A", "B")
    _offer(db, a, price=50_000_00)
    _offer(db, b, price=90_000_00)
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    assert "€50,000.00" in page
    assert "Unusually low" in page
    assert 'value="50,000.00"' in page


def test_missing_procurement(auth_client):
    assert auth_client.get("/procurements/999/offers").status_code == 404


# --- saving ---------------------------------------------------------------------------


def test_enter_offers(auth_client, db, procurement):
    a, b, c = _suppliers(db, procurement, "A", "B", "C")
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    resp = _post(auth_client, procurement, page, **{
        "A": {"status": "received", "price": "84.500,50", "received_at": "2026-12-01", "notes": " inkl. Lieferung "},
        "B": {"status": "no_offer", "price": "999"},  # the price is ignored for "no offer"
    }, _suppliers_by_name={"A": a, "B": b})
    assert resp.status_code == 302
    assert resp.headers["Location"] == _url(procurement)
    db.session.expire_all()
    assert (a.offer.status, a.offer.price_cents, a.offer.received_at, a.offer.notes) == (
        "received", 8_450_050, date(2026, 12, 1), "inkl. Lieferung")
    assert (b.offer.status, b.offer.price_cents) == ("no_offer", None)
    assert c.offer is None
    assert "Angebote gespeichert." in auth_client.get(_url(procurement)).get_data(as_text=True)


def test_edit_and_reset_to_pending(auth_client, db, procurement):
    a, b = _suppliers(db, procurement, "A", "B")
    _offer(db, a, price=100, notes="x")
    _offer(db, b, "no_offer")
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    data = _form_data(page)
    ia, ib = _index_of(data, a), _index_of(data, b)
    assert data[f"rows-{ia}-price"] == "1,00"
    data.update({f"rows-{ia}-price": "2,50", f"rows-{ib}-status": "pending"})
    auth_client.post(_url(procurement), data=data)
    db.session.expire_all()
    assert a.offer.price_cents == 250 and a.offer.notes == "x"
    assert b.offer is None
    assert db.session.query(Offer).count() == 1


def test_received_needs_price(auth_client, db, procurement):
    a, b = _suppliers(db, procurement, "A", "B")
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    data = _form_data(page)
    data.update({
        f"rows-{_index_of(data, a)}-status": "received",
        f"rows-{_index_of(data, b)}-status": "received",
        f"rows-{_index_of(data, b)}-price": "12,00",
    })
    resp = auth_client.post(_url(procurement), data=data)
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Bitte den Nettopreis eingeben." in body
    assert 'value="12,00"' in body  # B's input is kept
    assert db.session.query(Offer).count() == 0  # all or nothing


@pytest.mark.parametrize(("price", "message"), [("-5", "Darf nicht negativ sein."), ("abc", "Keine gültige Zahl."),
                                                ("1,234", "Höchstens 2 Nachkommastellen.")])
def test_invalid_price(auth_client, db, procurement, price, message):
    a, = _suppliers(db, procurement, "A")
    data = _form_data(auth_client.get(_url(procurement)).get_data(as_text=True))
    data.update({"rows-0-status": "received", "rows-0-price": price})
    body = auth_client.post(_url(procurement), data=data).get_data(as_text=True)
    assert message in body
    assert db.session.query(Offer).count() == 0


def test_invalid_status(auth_client, db, procurement):
    _suppliers(db, procurement, "A")
    data = _form_data(auth_client.get(_url(procurement)).get_data(as_text=True))
    data["rows-0-status"] = "awarded"
    assert auth_client.post(_url(procurement), data=data).status_code == 200
    assert db.session.query(Offer).count() == 0


def test_cannot_write_offers_of_another_procurement(auth_client, db, procurement):
    other = Procurement(reference_no="V-2", title="Other", cost_estimate_cents=0)
    db.session.add(other)
    foreign, = _suppliers(db, other, "Fremd")
    _suppliers(db, procurement, "A")
    data = _form_data(auth_client.get(_url(procurement)).get_data(as_text=True))
    data.update({"rows-1-supplier_id": str(foreign.id), "rows-1-status": "received", "rows-1-price": "1"})
    auth_client.post(_url(procurement), data=data)
    db.session.refresh(foreign)
    assert foreign.offer is None


def test_supplier_deleted_meanwhile_is_ignored(auth_client, db, procurement):
    a, b = _suppliers(db, procurement, "A", "B")
    data = _form_data(auth_client.get(_url(procurement)).get_data(as_text=True))
    ia = _index_of(data, a)
    db.session.delete(b)
    db.session.commit()
    data.update({f"rows-{ia}-status": "received", f"rows-{ia}-price": "1"})
    assert auth_client.post(_url(procurement), data=data).status_code == 302
    db.session.refresh(a)
    assert a.offer.price_cents == 100


def test_supplier_added_meanwhile_appears_after_failed_post(auth_client, db, procurement):
    a, = _suppliers(db, procurement, "A")
    data = _form_data(auth_client.get(_url(procurement)).get_data(as_text=True))
    _suppliers(db, procurement, "Neu")
    data.update({"rows-0-status": "received", "rows-0-price": ""})  # invalid -> page is shown again
    body = auth_client.post(_url(procurement), data=data).get_data(as_text=True)
    assert set(_rows(body)) == {"A", "Neu"}


def test_list_shows_best_price_after_entry(auth_client, db, procurement):
    a, = _suppliers(db, procurement, "A")
    data = _form_data(auth_client.get(_url(procurement)).get_data(as_text=True))
    data.update({"rows-0-status": "received", "rows-0-price": "77.000"})
    auth_client.post(_url(procurement), data=data)
    assert "77.000,00\xa0€" in auth_client.get("/").get_data(as_text=True)


def _summary_card(page, header):
    start = page.index(f"<header>{header}</header>")
    return page[start:page.index("</article>", start)]


def test_summary_savings_below_estimate(auth_client, db, procurement):
    a, = _suppliers(db, procurement, "A")
    _offer(db, a, price=90_000_00)  # estimate 100.000
    card = _summary_card(auth_client.get(_url(procurement)).get_data(as_text=True), "Einsparung ggü. Schätzung")
    assert "delta-green" in card and "10.000,00\xa0€" in card and "10\xa0% unter der Schätzung" in card
    assert "Mehrkosten" not in auth_client.get(_url(procurement)).get_data(as_text=True)


def test_summary_over_estimate(auth_client, db, procurement):
    a, = _suppliers(db, procurement, "A")
    _offer(db, a, price=104_200_00)  # 4.200 € (4,2 %) over the estimate of 100.000
    page = auth_client.get(_url(procurement)).get_data(as_text=True)
    card = _summary_card(page, "Mehrkosten ggü. Schätzung")
    assert "delta-red" in card
    assert "4.200,00\xa0€" in card and "-4.200" not in card  # shown as a positive amount
    assert "4,2\xa0% über der Schätzung" in card
    assert "Einsparung" not in page
