"""Milestone 1: the app starts, models and constraints work, i18n is wired up."""

import pytest
from flask_babel import force_locale, refresh
from sqlalchemy.exc import IntegrityError

from app.i18n import money, percent
from app.models import Offer, Procurement, Supplier, User


def test_index_uses_user_language(auth_client, user, db):
    resp = auth_client.get("/", headers={"Accept-Language": "en"})
    assert resp.status_code == 200
    assert "Vergaben" in resp.get_data(as_text=True)  # user.language wins over the browser

    user.language = "en"
    db.session.commit()
    refresh()  # the fixture's app context (and Babel's cached locale on g) spans requests
    assert "Procurements" in auth_client.get("/").get_data(as_text=True)


@pytest.mark.parametrize(("lang", "text"), [("de-DE,de;q=0.9", "Anmelden"), ("en-US", "Log in")])
def test_login_page_follows_browser_language(client, lang, text):
    resp = client.get("/login", headers={"Accept-Language": lang})
    assert text in resp.get_data(as_text=True)


@pytest.mark.parametrize(
    ("locale", "cents", "expected"),
    [("de", 123456, "1.234,56\xa0€"), ("en", 123456, "€1,234.56"), ("de", None, "–")],
)
def test_money_filter(app, locale, cents, expected):
    with app.test_request_context(), force_locale(locale):
        assert money(cents) == expected


def test_percent_filter(app):
    with app.test_request_context():
        with force_locale("de"):
            assert percent(19) == "19\xa0%"
            assert percent(-12.5) == "-12,5\xa0%"
        with force_locale("en"):
            assert percent(7.5, signed=True) == "+7.5%"


def _procurement(db, ref="V-2026-001"):
    p = Procurement(reference_no=ref, title="Laptops", cost_estimate_cents=100_000_00)
    db.session.add(p)
    db.session.commit()
    return p


def test_user_password(db):
    u = User(username="anna")
    u.set_password("secret")
    assert u.check_password("secret")
    assert not u.check_password("wrong")


def test_procurement_defaults(db):
    p = _procurement(db)
    assert str(p.vat_rate) == "19.00"
    assert p.created_at is not None


def test_reference_no_unique(db):
    _procurement(db)
    with pytest.raises(IntegrityError):
        _procurement(db)


def test_supplier_name_unique_per_procurement(db):
    p1, p2 = _procurement(db, "A"), _procurement(db, "B")
    db.session.add_all([Supplier(procurement=p1, name="X"), Supplier(procurement=p2, name="X")])
    db.session.commit()
    db.session.add(Supplier(procurement=p1, name="X"))
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_offer_price_required_when_received(db):
    s = Supplier(procurement=_procurement(db), name="X")
    db.session.add(Offer(supplier=s, status=Offer.STATUS_RECEIVED, price_cents=None))
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_offer_no_price_when_no_offer(db):
    s = Supplier(procurement=_procurement(db), name="X")
    db.session.add(Offer(supplier=s, status=Offer.STATUS_NO_OFFER, price_cents=100))
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_delete_procurement_cascades(db):
    p = _procurement(db)
    s = Supplier(procurement=p, name="X")
    db.session.add(Offer(supplier=s, status=Offer.STATUS_RECEIVED, price_cents=500))
    db.session.commit()
    db.session.delete(p)
    db.session.commit()
    assert db.session.query(Supplier).count() == 0
    assert db.session.query(Offer).count() == 0


def test_home_link_is_named_after_the_list(auth_client):
    page = auth_client.get("/procurements/new").get_data(as_text=True)
    assert '<a href="/" class="brand"><strong>Vergaben</strong></a>' in page
    assert page.count("Vergabe-App") == 1  # only the <title>; no footer
    assert "<footer" not in page
    # The directory link sits right next to the home link, in the left-hand menu.
    left_menu = page.split("<ul>")[1].split("</ul>")[0]
    assert 'href="/companies"' in left_menu
