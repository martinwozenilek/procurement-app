"""Milestone 13a: product lines, their links to companies and procurements, and the list filters."""

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import Company, Procurement, ProductLine, Supplier, company_product_line, procurement_product_line
from app.services import product_lines as svc
from app.services.errors import ValidationFailed


def _pl(db, title="Netzwerk", active=True, description=""):
    pl = ProductLine(title=title, title_key=svc.normalise_title(title), is_active=active, description=description)
    db.session.add(pl)
    db.session.commit()
    return pl


def _procurement(db, ref="VG.2026.1", title="Switches", lines=(), awarded=False):
    p = Procurement(reference_no=ref, title=title, cost_estimate_cents=1000, vat_rate=Decimal("19"))
    p.product_lines = list(lines)
    db.session.add(p)
    if awarded:
        s = Supplier(procurement=p, name=f"Winner {ref}")
        p.suppliers.append(s)
        db.session.flush()
        p.awarded_supplier = s
    db.session.commit()
    return p


def _company(db, name="Netz GmbH", lines=()):
    c = Company(name=name, name_key=name.casefold())
    c.product_lines = list(lines)
    db.session.add(c)
    db.session.commit()
    return c


def _links(db, table):
    return db.session.scalar(select(func.count()).select_from(table))


# --- service ------------------------------------------------------------------

def test_title_unique_case_insensitive(app, db):
    svc.save_product_line(None, "  Netz   werk ", "Beschreibung ")
    pl = db.session.scalar(select(ProductLine))
    assert (pl.title, pl.title_key, pl.description, pl.is_active) == ("Netz werk", "netz werk", "Beschreibung", True)
    with app.test_request_context(), pytest.raises(ValidationFailed) as e:
        svc.save_product_line(None, "NETZ WERK")
    assert "title" in e.value.fields
    svc.save_product_line(pl, "netz werk")  # renaming itself is fine
    assert pl.title == "netz werk"


def test_title_required(app, db):
    with app.test_request_context(), pytest.raises(ValidationFailed) as e:
        svc.save_product_line(None, "   ")
    assert "title" in e.value.fields


def test_delete_removes_only_links(app, db):
    pl = _pl(db)
    p = _procurement(db, lines=[pl])
    c = _company(db, lines=[pl])
    assert svc.link_counts(pl) == (1, 1)
    svc.delete_product_line(pl)
    db.session.expire_all()
    assert db.session.get(Procurement, p.id) and db.session.get(Company, c.id)
    assert _links(db, company_product_line) == 0 and _links(db, procurement_product_line) == 0


def test_deleting_procurement_or_company_removes_its_links(app, db):
    pl = _pl(db)
    p = _procurement(db, lines=[pl])
    c = _company(db, lines=[pl])
    db.session.delete(p)
    db.session.delete(c)
    db.session.commit()
    assert db.session.get(ProductLine, pl.id) is not None
    assert _links(db, company_product_line) == 0 and _links(db, procurement_product_line) == 0


def test_resolve_ids_rejects_unknown_and_new_archived(app, db):
    active, archived = _pl(db, "A"), _pl(db, "B", active=False)
    errors = {}
    assert svc.resolve_ids([active.id, active.id], [], errors) == [active]
    assert errors == {}
    svc.resolve_ids([999, archived.id], [], errors)
    assert len(errors["product_line_ids"]) == 2
    # An archived product line that is already linked may stay.
    errors = {}
    assert svc.resolve_ids([archived.id], [archived], errors) == [archived] and errors == {}


def test_choices_hide_archived_unless_linked(app, db):
    a, b = _pl(db, "A"), _pl(db, "B", active=False)
    assert svc.choices_for([]) == [a]
    assert svc.choices_for([b]) == [a, b]


def test_list_query_counts(app, db):
    pl = _pl(db)
    _procurement(db, "VG.2026.1", lines=[pl])
    _procurement(db, "VG.2026.2", lines=[pl], awarded=True)
    _company(db, lines=[pl])
    [(row_pl, companies, procurements, open_)] = db.session.execute(svc.list_query()).all()
    assert (row_pl, companies, procurements, open_) == (pl, 1, 2, 1)


def test_list_query_status_and_search(app, db):
    _pl(db, "Netzwerk")
    _pl(db, "Möbel", active=False)
    titles = lambda **kw: [r[0].title for r in db.session.execute(svc.list_query(**kw))]  # noqa: E731
    assert titles() == ["Netzwerk"]
    assert titles(status="archived") == ["Möbel"]
    assert titles(status="all") == ["Möbel", "Netzwerk"]
    assert titles(q="NETZ") == ["Netzwerk"]


def test_parse_filter(app, db):
    pl = _pl(db)
    assert svc.parse_filter(str(pl.id)) == pl.id
    assert svc.parse_filter("none") == "none"
    assert svc.parse_filter("999") is None and svc.parse_filter("x") is None and svc.parse_filter(None) is None


# --- pages ----------------------------------------------------------------------

def test_header_link_and_empty_overview(auth_client):
    page = auth_client.get("/product-lines").get_data(as_text=True)
    assert 'href="/product-lines"' in page and "Produktbereiche" in page
    assert "Ersten Produktbereich anlegen" in page


def test_create_edit_and_detail(auth_client, db):
    resp = auth_client.post("/product-lines/new", data={"title": "Netzwerk", "description": "Switches"})
    pl = db.session.scalar(select(ProductLine))
    assert resp.status_code == 302 and resp.headers["Location"] == f"/product-lines/{pl.id}"
    page = auth_client.post("/product-lines/new", data={"title": "netzwerk"}).get_data(as_text=True)
    assert "existiert bereits" in page
    auth_client.post(f"/product-lines/{pl.id}/edit", data={"title": "LAN", "description": ""})
    assert (pl.title, pl.description) == ("LAN", "")
    _procurement(db, lines=[pl])
    _company(db, lines=[pl])
    page = auth_client.get(f"/product-lines/{pl.id}").get_data(as_text=True)
    assert "VG.2026.1" in page and "Netz GmbH" in page


def test_archive_and_delete_pages(auth_client, db):
    pl = _pl(db)
    _procurement(db, lines=[pl])
    page = auth_client.get(f"/product-lines/{pl.id}/edit").get_data(as_text=True)
    assert "0 Lieferanten und 1 Vergaben" in page
    auth_client.post(f"/product-lines/{pl.id}/archive", data={"active": "0"})
    assert pl.is_active is False
    auth_client.post(f"/product-lines/{pl.id}/archive", data={"active": "1"})
    assert pl.is_active is True
    resp = auth_client.post(f"/product-lines/{pl.id}/delete")
    assert resp.status_code == 302 and db.session.scalar(select(ProductLine)) is None
    assert db.session.scalar(select(Procurement)) is not None


def test_unknown_product_line_404(auth_client):
    assert auth_client.get("/product-lines/99").status_code == 404


def test_requires_login(client):
    assert client.get("/product-lines").status_code == 302


def _procurement_form(**overrides):
    data = {"reference_no": "VG.2026.7", "title": "Notebooks", "description": "", "cost_estimate": "1000",
            "vat_rate": "19"}
    data.update(overrides)
    return data


def test_procurement_form_sets_and_replaces_links(auth_client, db):
    a, b = _pl(db, "A"), _pl(db, "B")
    auth_client.post("/procurements/new", data=_procurement_form(product_line_ids=[str(a.id), str(b.id)]))
    p = db.session.scalar(select(Procurement))
    assert p.product_lines == [a, b]
    page = auth_client.get(f"/procurements/{p.id}/edit").get_data(as_text=True)
    assert page.count('name="product_line_ids"') == 2 and page.count("checked") >= 2
    auth_client.post(f"/procurements/{p.id}/edit", data=_procurement_form(product_line_ids=[str(b.id)]))
    assert p.product_lines == [b]
    auth_client.post(f"/procurements/{p.id}/edit", data=_procurement_form())  # nothing ticked
    assert p.product_lines == []


def test_procurement_form_rejects_archived_not_linked(auth_client, db):
    archived = _pl(db, "Alt", active=False)
    resp = auth_client.post("/procurements/new", data=_procurement_form(product_line_ids=[str(archived.id)]))
    assert resp.status_code == 200 and db.session.scalar(select(Procurement)) is None


def test_archived_linked_stays_selectable(auth_client, db):
    pl = _pl(db, "Alt")
    p = _procurement(db, lines=[pl])
    svc.set_active(pl, False)
    page = auth_client.get(f"/procurements/{p.id}/edit").get_data(as_text=True)
    assert "Alt (archiviert)" in page
    auth_client.post(f"/procurements/{p.id}/edit",
                     data=_procurement_form(reference_no=p.reference_no, product_line_ids=[str(pl.id)]))
    assert p.product_lines == [pl]


def test_company_form_sets_links(auth_client, db):
    a = _pl(db, "A")
    auth_client.post("/companies/new", data={"name": "Neu GmbH", "product_line_ids": [str(a.id)]})
    c = db.session.scalar(select(Company))
    assert c.product_lines == [a]
    page = auth_client.get(f"/companies/{c.id}").get_data(as_text=True)
    assert f'href="/product-lines/{a.id}"' in page
    auth_client.post(f"/companies/{c.id}/edit", data={"name": "Neu GmbH"})
    assert c.product_lines == []


def test_links_are_independent(auth_client, db):
    """Assigning a procurement does not assign its suppliers' companies."""
    pl = _pl(db)
    p = _procurement(db, lines=[pl])
    p.suppliers.append(Supplier(procurement=p, name="Lieferant GmbH"))
    db.session.commit()
    assert p.suppliers[0].company.product_lines == []


def test_procurement_list_filter(auth_client, db):
    a, b = _pl(db, "A"), _pl(db, "B")
    _procurement(db, "VG.2026.1", "Eins", lines=[a])
    _procurement(db, "VG.2026.2", "Zwei", lines=[a, b])
    _procurement(db, "VG.2026.3", "Drei")

    def refs(**args):
        page = auth_client.get("/", query_string={"award": "all", **args}).get_data(as_text=True)
        return [r for r in ("VG.2026.1", "VG.2026.2", "VG.2026.3") if r in page]

    assert refs() == ["VG.2026.1", "VG.2026.2", "VG.2026.3"]
    assert refs(product_line=a.id) == ["VG.2026.1", "VG.2026.2"]
    assert refs(product_line=b.id) == ["VG.2026.2"]
    assert refs(product_line="none") == ["VG.2026.3"]
    assert refs(product_line="999") == ["VG.2026.1", "VG.2026.2", "VG.2026.3"]  # unknown: all


def test_company_list_filter(auth_client, db):
    a = _pl(db, "A")
    _company(db, "Alpha GmbH", lines=[a])
    _company(db, "Beta GmbH")

    def names(**args):
        page = auth_client.get("/companies", query_string=args).get_data(as_text=True)
        return [n for n in ("Alpha GmbH", "Beta GmbH") if n in page]

    assert names() == ["Alpha GmbH", "Beta GmbH"]
    assert names(product_line=a.id) == ["Alpha GmbH"]
    assert names(product_line="none") == ["Beta GmbH"]


def test_filter_hidden_without_product_lines(auth_client):
    assert 'name="product_line"' not in auth_client.get("/").get_data(as_text=True)
