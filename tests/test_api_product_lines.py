"""Milestone 13b: product lines in the JSON API and the MCP server."""

import asyncio
import json

import httpx
import pytest

from app.models import Company, Procurement, ProductLine
from app.services.tokens import create_token
from procurement_mcp.client import ProcurementApi
from procurement_mcp.server import build_server


@pytest.fixture
def token(db, user):
    _, token = create_token(user, "test")
    db.session.commit()
    return token


@pytest.fixture
def api(client, token):
    headers = {"Authorization": f"Bearer {token}"}

    class Api:
        def __getattr__(self, method):
            def call(path, json=None, **kw):
                return getattr(client, method)("/api/v1" + path, headers=headers, json=json, **kw)
            return call
    return Api()


def _pl(db, title, active=True):
    pl = ProductLine(title=title, title_key=title.casefold(), is_active=active)
    db.session.add(pl)
    db.session.commit()
    return pl


def test_crud(api, db):
    resp = api.post("/product-lines", {"title": " Netz  werk ", "description": "LAN"})
    assert resp.status_code == 201
    pl = resp.get_json()
    assert resp.headers["Location"] == f"/api/v1/product-lines/{pl['id']}"
    assert (pl["title"], pl["description"], pl["is_active"], pl["company_count"]) == ("Netz werk", "LAN", True, 0)
    assert api.post("/product-lines", {"title": "NETZ WERK"}).status_code == 422
    assert api.post("/product-lines", {"title": "x", "colour": "red"}).get_json()["error"]["fields"] == {
        "colour": ["Unknown field."]}

    resp = api.patch(f"/product-lines/{pl['id']}", {"is_active": False})
    assert resp.status_code == 200 and resp.get_json()["is_active"] is False
    assert resp.get_json()["title"] == "Netz werk"
    assert api.get("/product-lines").get_json()["items"] == []
    assert [i["id"] for i in api.get("/product-lines?status=archived").get_json()["items"]] == [pl["id"]]
    assert api.get("/product-lines?status=x").status_code == 400

    assert api.delete(f"/product-lines/{pl['id']}").status_code == 204
    assert api.get(f"/product-lines/{pl['id']}").status_code == 404


def test_links_through_procurement_and_company(api, db):
    a, b = _pl(db, "A"), _pl(db, "B")
    resp = api.post("/procurements", {"reference_no": "VG.2026.1", "title": "x", "product_line_ids": [a.id, b.id]})
    assert resp.status_code == 201
    p = resp.get_json()
    assert [x["title"] for x in p["product_lines"]] == ["A", "B"]
    # PATCH without product_line_ids keeps them; with them replaces the whole set.
    assert len(api.patch(f"/procurements/{p['id']}", {"title": "y"}).get_json()["product_lines"]) == 2
    assert [x["id"] for x in api.patch(f"/procurements/{p['id']}", {"product_line_ids": [b.id]})
            .get_json()["product_lines"]] == [b.id]

    c = api.post("/companies", {"name": "Netz GmbH", "product_line_ids": [a.id]}).get_json()
    assert [x["id"] for x in c["product_lines"]] == [a.id]
    assert api.patch(f"/companies/{c['id']}", {"product_line_ids": []}).get_json()["product_lines"] == []

    detail = api.get(f"/product-lines/{b.id}").get_json()
    assert [x["reference_no"] for x in detail["procurements"]] == ["VG.2026.1"]
    assert (detail["procurement_count"], detail["open_procurement_count"]) == (1, 1)


def test_link_validation(api, db):
    archived = _pl(db, "Alt", active=False)
    resp = api.post("/procurements", {"reference_no": "VG.2026.1", "title": "x", "product_line_ids": [archived.id, 99]})
    assert resp.status_code == 422
    assert len(resp.get_json()["error"]["fields"]["product_line_ids"]) == 2
    for bad in ("1", [True], ["1"]):
        resp = api.post("/companies", {"name": "X", "product_line_ids": bad})
        assert resp.status_code == 422 and "product_line_ids" in resp.get_json()["error"]["fields"]


def test_list_filters(api, db):
    a = _pl(db, "A")
    p1 = Procurement(reference_no="VG.2026.1", title="x")
    p1.product_lines = [a]
    db.session.add_all([p1, Procurement(reference_no="VG.2026.2", title="y")])
    c = Company(name="Alpha", name_key="alpha")
    c.product_lines = [a]
    db.session.add_all([c, Company(name="Beta", name_key="beta")])
    db.session.commit()

    refs = lambda q: [i["reference_no"] for i in api.get("/procurements" + q).get_json()["items"]]  # noqa: E731
    assert refs(f"?product_line={a.id}") == ["VG.2026.1"]
    assert refs("?product_line=none") == ["VG.2026.2"]
    names = lambda q: [i["name"] for i in api.get("/companies" + q).get_json()["items"]]  # noqa: E731
    assert names(f"?product_line={a.id}") == ["Alpha"]
    assert names("?product_line=none") == ["Beta"]
    for bad in ("99", "x"):
        assert api.get(f"/procurements?product_line={bad}").status_code == 400
        assert api.get(f"/companies?product_line={bad}").status_code == 400


# --- MCP ------------------------------------------------------------------------

@pytest.fixture
def mcp(app, token):
    return build_server(ProcurementApi("http://app", token, transport=httpx.WSGITransport(app=app)))


def call(mcp, tool, **args):
    result = asyncio.run(mcp.call_tool(tool, args))
    assert not result.is_error, result.content
    if result.structured_content is not None:
        return result.structured_content.get("result", result.structured_content)
    return json.loads(result.content[0].text)


def test_mcp_product_lines(mcp, db):
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {"list_product_lines", "get_product_line", "create_product_line", "update_product_line"} <= names
    assert "delete_product_line" not in names

    pl = call(mcp, "create_product_line", title="Netzwerk")
    prefix = call(mcp, "get_config")["reference_prefix_current_year"]
    p = call(mcp, "create_procurement", reference_no=prefix + "P1", title="Switches", product_line_ids=[pl["id"]])
    c = call(mcp, "create_company", name="Netz GmbH", product_line_ids=[pl["id"]])
    call(mcp, "create_procurement", reference_no=prefix + "P2", title="Stühle")

    assert [i["id"] for i in call(mcp, "list_procurements", product_line=pl["id"])["items"]] == [p["id"]]
    assert [i["reference_no"] for i in call(mcp, "list_procurements", product_line="none")["items"]] == [prefix + "P2"]
    assert [i["id"] for i in call(mcp, "list_companies", product_line=pl["id"])["items"]] == [c["id"]]
    detail = call(mcp, "get_product_line", product_line_id=pl["id"])
    assert (detail["company_count"], detail["procurement_count"]) == (1, 1)

    call(mcp, "update_procurement", procurement_id=p["id"], product_line_ids=[])
    assert call(mcp, "update_product_line", product_line_id=pl["id"], is_active=False)["is_active"] is False
    assert call(mcp, "list_product_lines")["items"] == []
