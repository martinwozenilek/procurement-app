"""Milestone 3: list, create, edit and delete procurements (step 1)."""

from decimal import Decimal

import pytest
from flask_babel import force_locale, refresh
from sqlalchemy import select

from app.i18n import parse_decimal_input
from app.models import Offer, Procurement, Supplier


def _form(**overrides):
    data = {
        "reference_no": "VG.2026.001",
        "title": "Laptops",
        "description": "50 Notebooks",
        "cost_estimate": "12.345,67",
        "vat_rate": "19",
    }
    data.update(overrides)
    return data


def _make(db, user=None, ref="V-1", estimate=100_000, **kw):
    p = Procurement(reference_no=ref, title=kw.pop("title", "T"), cost_estimate_cents=estimate, **kw)
    db.session.add(p)
    db.session.commit()
    return p


def _all(db):
    return db.session.scalars(select(Procurement)).all()


# --- parsing typed numbers -----------------------------------------------------


@pytest.mark.parametrize(
    ("locale", "text", "expected"),
    [
        ("de", "12.345,67", Decimal("12345.67")),
        ("de", "1234,5", Decimal("1234.5")),
        ("de", " 1.000 € ", Decimal("1000")),
        ("de", "0", Decimal("0")),
        ("en", "12,345.67", Decimal("12345.67")),
        ("en", "€1,000", Decimal("1000")),
        ("de", "-5", Decimal("-5")),  # sign is allowed here, ranges are checked by the form
    ],
)
def test_parse_decimal_input(app, locale, text, expected):
    with app.test_request_context(), force_locale(locale):
        assert parse_decimal_input(text, 2) == expected


@pytest.mark.parametrize(
    ("locale", "text"),
    [("de", "12,345.67"), ("en", "12.345,67"), ("de", "abc"), ("de", "NaN"),
     ("de", "Infinity"), ("de", "1e5"), ("de", "1,234"), ("en", "1.234")],
)
def test_parse_decimal_input_rejects(app, locale, text):
    # "1,234" in de and "1.234" in en are 3 decimals: too many for money.
    with app.test_request_context(), force_locale(locale), pytest.raises(ValueError):
        parse_decimal_input(text, 2)


# --- list ------------------------------------------------------------------------


def test_list_empty(auth_client):
    page = auth_client.get("/").get_data(as_text=True)
    assert "Noch keine Vergaben vorhanden." in page


def test_list_shows_counts_and_best_price(auth_client, db):
    p = _make(db, ref="V-7", title="Drucker", estimate=500_000)
    a, b, c, d = (Supplier(procurement=p, name=n) for n in "ABCD")
    db.session.add_all([
        Offer(supplier=a, status="received", price_cents=420_000),
        Offer(supplier=b, status="received", price_cents=399_950),
        Offer(supplier=c, status="no_offer"),
        d,  # pending
    ])
    db.session.commit()
    page = auth_client.get("/").get_data(as_text=True)
    assert "V-7" in page and "Drucker" in page
    assert "5.000,00\xa0€" in page  # estimate
    assert "3.999,50\xa0€" in page  # best received offer
    assert ">4</a>" in page          # suppliers
    assert ">2</a>" in page          # received offers


def test_list_counts_are_per_procurement(auth_client, db):
    # Regression: the offer count once counted received offers across all procurements.
    p1 = _make(db, ref="V-1", title="Eins")
    _make(db, ref="V-2", title="Zwei")
    s = Supplier(procurement=p1, name="A")
    db.session.add(Offer(supplier=s, status="received", price_cents=100))
    db.session.commit()
    page = auth_client.get("/").get_data(as_text=True)
    row = page[page.index("Zwei"):page.index("</tr>", page.index("Zwei"))]
    assert row.count(">0</a>") == 2  # 0 suppliers, 0 offers
    assert "–" in row                # no best price


def test_list_shows_creator_display_name(auth_client, db, user):
    from app.models import User

    nameless = User(username="bob", display_name="", password_hash="x")
    db.session.add(nameless)
    db.session.commit()
    _make(db, ref="V-1", title="Eins", created_by_id=user.id)
    _make(db, ref="V-2", title="Zwei", created_by_id=nameless.id)
    _make(db, ref="V-3", title="Drei")  # e.g. seeded without --user

    page = auth_client.get("/").get_data(as_text=True)
    assert "<th>Angelegt von</th>" in page

    def row(title):
        start = page.index(f"<td>{title}</td>")
        return page[start:page.index("</tr>", start)]

    assert "<td>Anna Admin</td>" in row("Eins")
    assert "<td>bob</td>" in row("Zwei")   # falls back to the username
    assert "<td>–</td>" in row("Drei")


def test_list_loads_creators_in_one_query(auth_client, db, user):
    from sqlalchemy import event

    from app.models import User

    for i in range(5):  # a different creator per row, so each would need its own query
        creator = User(username=f"u{i}", display_name=f"User {i}", password_hash="x")
        db.session.add(creator)
        db.session.flush()
        _make(db, ref=f"V-{i}", title=f"T{i}", created_by_id=creator.id)
    db.session.expire_all()
    statements = []
    listener = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(db.engine, "before_cursor_execute", listener)
    try:
        auth_client.get("/")
    finally:
        event.remove(db.engine, "before_cursor_execute", listener)
    user_queries = [s for s in statements if 'FROM "user"' in s or "FROM user" in s]
    assert len(user_queries) <= 2, user_queries  # the logged-in user + at most one, not one per row


# --- create ----------------------------------------------------------------------


def test_new_form_has_defaults(auth_client):
    page = auth_client.get("/procurements/new").get_data(as_text=True)
    assert 'value="0,00"' in page
    assert 'value="19"' in page


def test_create(auth_client, db, user):
    resp = auth_client.post("/procurements/new", data=_form())
    p = _all(db)[0]
    assert resp.status_code == 302
    assert resp.headers["Location"] == f"/procurements/{p.id}/suppliers"
    assert p.reference_no == "VG.2026.001"
    assert p.cost_estimate_cents == 1_234_567
    assert p.vat_rate == Decimal("19")
    assert p.created_by_id == user.id


def test_create_english_input(auth_client, db, user):
    user.language = "en"
    db.session.commit()
    refresh()
    auth_client.post("/procurements/new", data=_form(cost_estimate="12,345.67", vat_rate="7.5"))
    p = _all(db)[0]
    assert p.cost_estimate_cents == 1_234_567
    assert p.vat_rate == Decimal("7.5")


def test_create_strips_whitespace(auth_client, db):
    auth_client.post("/procurements/new", data=_form(reference_no="  vg.2026.9s  ", title=" X "))
    p = _all(db)[0]
    assert (p.reference_no, p.title) == ("VG.2026.9S", "X")


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"reference_no": ""}, "Dieses Feld wird benötigt."),
        ({"title": ""}, "Dieses Feld wird benötigt."),
        ({"cost_estimate": ""}, "Dieses Feld wird benötigt."),
        ({"cost_estimate": "-1"}, "Darf nicht negativ sein."),
        ({"cost_estimate": "abc"}, "Keine gültige Zahl."),
        ({"cost_estimate": "1,234"}, "Höchstens 2 Nachkommastellen."),
        ({"vat_rate": "101"}, "Muss zwischen 0 und 100 liegen."),
        ({"vat_rate": "-1"}, "Muss zwischen 0 und 100 liegen."),
    ],
)
def test_create_validation(auth_client, db, overrides, message):
    resp = auth_client.post("/procurements/new", data=_form(**overrides))
    assert resp.status_code == 200
    assert message in resp.get_data(as_text=True)
    assert _all(db) == []


def test_invalid_input_is_shown_again(auth_client):
    page = auth_client.post("/procurements/new", data=_form(cost_estimate="abc")).get_data(as_text=True)
    assert 'value="abc"' in page
    assert 'aria-invalid="true"' in page


def test_create_duplicate_reference_no(auth_client, db):
    _make(db, ref="VG.2026.001")
    resp = auth_client.post("/procurements/new", data=_form())
    assert "Diese Vergabenummer ist bereits vergeben." in resp.get_data(as_text=True)
    assert len(_all(db)) == 1


# --- edit ------------------------------------------------------------------------


def test_edit_form_shows_values_in_locale(auth_client, db):
    p = _make(db, estimate=1_234_567, vat_rate=Decimal("7.00"))
    page = auth_client.get(f"/procurements/{p.id}/edit").get_data(as_text=True)
    assert 'value="12.345,67"' in page
    assert 'value="7"' in page


def test_edit(auth_client, db):
    p = _make(db, ref="VG.2026.1")
    resp = auth_client.post(f"/procurements/{p.id}/edit", data=_form(reference_no="VG.2026.1", title="Neu"))
    assert resp.headers["Location"] == f"/procurements/{p.id}/edit"
    db.session.refresh(p)
    assert p.title == "Neu"
    assert p.cost_estimate_cents == 1_234_567


def test_edit_save_and_continue(auth_client, db):
    p = _make(db, ref="VG.2026.1")
    page = auth_client.get(f"/procurements/{p.id}/edit").get_data(as_text=True)
    assert 'value="continue"' in page
    resp = auth_client.post(f"/procurements/{p.id}/edit",
                            data=_form(reference_no="VG.2026.1", title="Neu") | {"action": "continue"})
    assert resp.headers["Location"] == f"/procurements/{p.id}/suppliers"


def test_edit_to_existing_reference_no(auth_client, db):
    _make(db, ref="VG.2026.1")
    p2 = _make(db, ref="VG.2026.2")
    resp = auth_client.post(f"/procurements/{p2.id}/edit", data=_form(reference_no="vg.2026.1"))
    assert "Diese Vergabenummer ist bereits vergeben." in resp.get_data(as_text=True)
    db.session.refresh(p2)
    assert p2.reference_no == "VG.2026.2"


def test_edit_missing_procurement(auth_client):
    assert auth_client.get("/procurements/999/edit").status_code == 404


# --- delete ----------------------------------------------------------------------


def test_delete_cascades(auth_client, db):
    p = _make(db)
    s = Supplier(procurement=p, name="A")
    db.session.add(Offer(supplier=s, status="received", price_cents=1))
    db.session.commit()
    resp = auth_client.post(f"/procurements/{p.id}/delete")
    assert resp.headers["Location"] == "/"
    assert _all(db) == []
    assert db.session.query(Supplier).count() == 0
    assert db.session.query(Offer).count() == 0


def test_delete_requires_post(auth_client, db):
    p = _make(db)
    assert auth_client.get(f"/procurements/{p.id}/delete").status_code == 405


def test_delete_missing(auth_client):
    assert auth_client.post("/procurements/999/delete").status_code == 404


# --- steps ----------------------------------------------------------------------


def test_stepper_links(auth_client, db):
    p = _make(db)
    page = auth_client.get(f"/procurements/{p.id}/edit").get_data(as_text=True)
    assert f'href="/procurements/{p.id}/suppliers"' in page
    assert f'href="/procurements/{p.id}/offers"' in page
    assert auth_client.get(f"/procurements/{p.id}/suppliers").status_code == 200
    assert auth_client.get(f"/procurements/{p.id}/offers").status_code == 200


@pytest.mark.parametrize("url", ["/procurements/new", "/procurements/1/edit", "/procurements/1/suppliers"])
def test_pages_require_login(client, url):
    assert client.get(url).status_code == 302


# --- reference number format ----------------------------------------------------------


def test_new_form_is_prefilled_with_prefix_and_year(auth_client):
    from datetime import date

    page = auth_client.get("/procurements/new").get_data(as_text=True)
    assert f'value="VG.{date.today().year}."' in page


@pytest.mark.parametrize("ref", ["VG.2026.114S", "VG.2025.7", "VG.2027.A-12", "vg.2026.114s"])
def test_reference_no_valid(auth_client, db, ref):
    resp = auth_client.post("/procurements/new", data=_form(reference_no=ref))
    assert resp.status_code == 302
    assert _all(db)[0].reference_no == ref.upper()


@pytest.mark.parametrize(
    "ref", ["VG.2026.", "VG.2026", "V-2026-001", "VG.26.114S", "VG.2026.114 S", "VG.2026.-1", "XYZ.2026.1"]
)
def test_reference_no_invalid(auth_client, db, ref):
    page = auth_client.post("/procurements/new", data=_form(reference_no=ref)).get_data(as_text=True)
    assert "Format VG.Jahr.ID" in page
    assert _all(db) == []


def test_reference_prefix_comes_from_config(app, auth_client, db):
    app.config["REFERENCE_PREFIX"] = "ABC"
    assert 'value="ABC.' in auth_client.get("/procurements/new").get_data(as_text=True)
    assert auth_client.post("/procurements/new", data=_form(reference_no="ABC.2026.1")).status_code == 302


# --- list filters -----------------------------------------------------------------------


@pytest.fixture
def filter_data(db, user):
    """open/no offers, open/partial, open/complete (by someone else), awarded."""
    from app.models import User

    other = User(username="bert", password_hash="x")
    db.session.add(other)
    db.session.commit()
    none = _make(db, ref="VG.2026.1", title="Ohne Angebote", created_by_id=user.id,
                 suppliers=[Supplier(name="A"), Supplier(name="B", offer=Offer(status="no_offer"))])
    partial = _make(db, ref="VG.2026.2", title="Teilweise", created_by_id=user.id,
                    suppliers=[Supplier(name="A", offer=Offer(status="received", price_cents=1)), Supplier(name="B")])
    complete = _make(db, ref="VG.2026.3", title="Komplett", created_by_id=other.id,
                     suppliers=[Supplier(name="A", offer=Offer(status="received", price_cents=1))])
    awarded = _make(db, ref="VG.2026.4", title="Vergeben", created_by_id=user.id,
                    suppliers=[Supplier(name="A", offer=Offer(status="received", price_cents=1))])
    awarded.awarded_supplier = awarded.suppliers[0]
    db.session.commit()
    return none, partial, complete, awarded


def _titles(client, query=""):
    page = client.get("/" + query).get_data(as_text=True)
    return {t for t in ("Ohne Angebote", "Teilweise", "Komplett", "Vergeben") if f"<td>{t}</td>" in page}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("", {"Ohne Angebote", "Teilweise", "Komplett"}),  # default: open only
        ("?award=awarded", {"Vergeben"}),
        ("?award=all", {"Ohne Angebote", "Teilweise", "Komplett", "Vergeben"}),
        ("?offers=none", {"Ohne Angebote"}),
        ("?offers=partial", {"Teilweise"}),
        ("?mine=1", {"Ohne Angebote", "Teilweise"}),
        ("?award=all&mine=1", {"Ohne Angebote", "Teilweise", "Vergeben"}),
        ("?award=bogus&offers=bogus", {"Ohne Angebote", "Teilweise", "Komplett"}),
    ],
)
def test_list_filters(auth_client, filter_data, query, expected):
    assert _titles(auth_client, query) == expected


def test_list_filter_form_keeps_selection(auth_client, filter_data):
    page = auth_client.get("/?award=awarded&offers=partial&mine=1").get_data(as_text=True)
    assert '<option value="awarded" selected>' in page
    assert '<option value="partial" selected>' in page
    assert 'name="mine" value="1" checked' in page
    assert "Zurücksetzen" in page
    assert "Zurücksetzen" not in auth_client.get("/").get_data(as_text=True)


def test_list_no_match_message(auth_client, db):
    p = _make(db, suppliers=[Supplier(name="A", offer=Offer(status="received", price_cents=1))])
    p.awarded_supplier = p.suppliers[0]
    db.session.commit()
    page = auth_client.get("/").get_data(as_text=True)
    assert "Keine Vergaben für diesen Filter." in page
    assert "Noch keine Vergaben" not in page


def test_heading_is_reference_no_then_title(auth_client, db):
    p = _make(db, ref="VG.2026.5", title="Beamer")
    for url in (f"/procurements/{p.id}/edit", f"/procurements/{p.id}/suppliers", f"/procurements/{p.id}/offers"):
        page = auth_client.get(url).get_data(as_text=True)
        assert '<span class="reference-no">VG.2026.5</span> – Beamer</h1>' in page


def test_reference_prefix_template(app, auth_client, db):
    from datetime import date

    app.config["REFERENCE_PREFIX"] = "itv-{year}/"
    page = auth_client.get("/procurements/new").get_data(as_text=True)
    assert f'value="ITV-{date.today().year}/"' in page
    assert "Format: ITV-Jahr/ID" in page
    page = auth_client.post("/procurements/new", data=_form(reference_no="ITV.2026.1")).get_data(as_text=True)
    assert "Format ITV-Jahr/ID" in page
    assert auth_client.post("/procurements/new", data=_form(reference_no="ITV-2026/1")).status_code == 302


def test_broken_reference_prefix_fails_at_startup():
    from app import create_app
    from default_config import TestConfig

    class Broken(TestConfig):
        REFERENCE_PREFIX = "VG.{month}."

    with pytest.raises(ValueError, match="month"):
        create_app(Broken)


@pytest.mark.parametrize("url", ["/", "/companies"])
def test_list_filters_apply_on_change(auth_client, url):
    page = auth_client.get(url).get_data(as_text=True)
    assert 'class="filter-bar" data-auto-submit' in page
    assert "filters.js" in page
    assert ">Filtern</button>" in page  # still there for browsers without JavaScript
    assert auth_client.get("/static/filters.js").status_code == 200
