"""Read-only JSON API (/api/v1) and API tokens."""

import re
from datetime import date
from decimal import Decimal

import pytest

from app.models import ApiToken, Company, Offer, Procurement, Supplier
from app.services.tokens import create_token, revoke_token


@pytest.fixture
def token(db, user):
    _, plain = create_token(user, "test")
    db.session.commit()
    return plain


@pytest.fixture
def api(client, token):
    class Api:
        def get(self, path, **kw):
            return client.get("/api/v1" + path, headers={"Authorization": f"Bearer {token}"}, **kw)
    return Api()


@pytest.fixture
def procurement(db, user):
    p = Procurement(reference_no="VG.2026.1", title="Laptops", description="40 Geräte",
                    cost_estimate_cents=100_000_00, created_by=user)
    db.session.add(p)
    db.session.flush()
    a = Supplier(procurement=p, name="Alpha GmbH")
    b = Supplier(procurement=p, name="Beta AG")
    c = Supplier(procurement=p, name="Gamma KG")
    db.session.add_all([a, b, c])
    db.session.flush()
    db.session.add_all([
        Offer(supplier=a, status="received", price_cents=90_000_00, received_at=date(2026, 12, 1)),
        Offer(supplier=b, status="received", price_cents=95_000_00),
    ])
    db.session.commit()
    return p


# --- auth -------------------------------------------------------------------

@pytest.mark.parametrize("header", [None, "Bearer", "Bearer nope", "Basic abc", "Bearer pa_0000_x"])
def test_requires_valid_token(client, token, header):
    headers = {"Authorization": header} if header else {}
    resp = client.get("/api/v1/me", headers=headers)
    assert resp.status_code == 401
    assert resp.json["error"]["code"] == "unauthorized"
    assert resp.headers["WWW-Authenticate"].startswith("Bearer")


def test_wrong_secret_with_valid_prefix(client, token):
    prefix = token.split("_")[1]
    assert client.get("/api/v1/me", headers={"Authorization": f"Bearer pa_{prefix}_wrong"}).status_code == 401


def test_session_cookie_is_not_enough(auth_client):
    assert auth_client.get("/api/v1/me").status_code == 401


def test_revoked_token(db, client, user, token):
    row = db.session.scalars(db.select(ApiToken)).one()
    revoke_token(row)
    db.session.commit()
    assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_me_and_last_used(db, api, user):
    resp = api.get("/me")
    assert resp.status_code == 200
    assert resp.json["username"] == "anna"
    assert db.session.scalars(db.select(ApiToken)).one().last_used_at is not None


def test_only_hash_is_stored(db, token):
    row = db.session.scalars(db.select(ApiToken)).one()
    assert token not in (row.token_hash, row.token_prefix)
    assert re.fullmatch(r"[0-9a-f]{64}", row.token_hash)


def test_unknown_api_url_gives_json_404(api):
    resp = api.get("/nope")
    assert resp.status_code == 404 and resp.json["error"]["code"] == "not_found"


def test_method_not_allowed(client, token):
    resp = client.post("/api/v1/me", headers={"Authorization": f"Bearer {token}"}, json={})
    assert resp.status_code == 405 and resp.is_json


def test_web_pages_still_need_login(client, token):
    # A bearer token does not log in to the web pages.
    resp = client.get("/", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 302


# --- procurements -----------------------------------------------------------

def test_list_defaults_to_all(db, api, procurement, user):
    other = Procurement(reference_no="VG.2026.2", title="Beamer", awarded_supplier=None)
    db.session.add(other)
    db.session.commit()
    procurement.awarded_supplier = procurement.suppliers[0]
    db.session.commit()
    resp = api.get("/procurements")
    assert resp.json["total"] == 2
    assert {i["reference_no"] for i in resp.json["items"]} == {"VG.2026.1", "VG.2026.2"}
    assert [i["reference_no"] for i in api.get("/procurements?award=open").json["items"]] == ["VG.2026.2"]
    assert [i["reference_no"] for i in api.get("/procurements?mine=1").json["items"]] == ["VG.2026.1"]
    assert [i["reference_no"] for i in api.get("/procurements?q=beam").json["items"]] == ["VG.2026.2"]


def test_list_numbers_are_machine_format(api, procurement):
    item = api.get("/procurements").json["items"][0]
    assert item["estimate_net_cents"] == 100_000_00
    assert item["estimate_gross_cents"] == 119_000_00
    assert item["vat_rate"] == "19.00"
    assert item["best_price_net_cents"] == 90_000_00
    assert item["supplier_count"] == 3 and item["offers_received"] == 2
    assert item["created_at"].endswith("Z")


@pytest.mark.parametrize("qs", ["award=x", "offers=x", "mine=maybe", "limit=0", "limit=201", "offset=-1", "limit=a"])
def test_list_rejects_bad_parameters(api, qs):
    resp = api.get("/procurements?" + qs)
    assert resp.status_code == 400 and resp.json["error"]["code"] == "invalid_parameter"


def test_pagination(db, api, user):
    db.session.add_all([Procurement(reference_no=f"VG.2026.{i}", title=f"P{i}") for i in range(5)])
    db.session.commit()
    resp = api.get("/procurements?limit=2&offset=4").json
    assert resp["total"] == 5 and resp["limit"] == 2 and resp["offset"] == 4 and len(resp["items"]) == 1


def test_detail(api, procurement):
    body = api.get(f"/procurements/{procurement.id}").json
    assert body["description"] == "40 Geräte"
    assert [s["name"] for s in body["suppliers"]] == ["Alpha GmbH", "Beta AG", "Gamma KG"]
    alpha = body["suppliers"][0]
    assert alpha["offers"][0] == {"lot_id": procurement.single_lot.id, "lot_number": 1, "status": "received", "price_net_cents": 90_000_00, "price_gross_cents": 107_100_00,
                              "received_at": "2026-12-01", "notes": ""}
    assert body["suppliers"][2]["offers"][0]["status"] == "pending"
    assert body["lots"][0]["award"] is None and body["below_min_suppliers"] is False


def test_detail_404(api):
    resp = api.get("/procurements/999")
    assert resp.status_code == 404 and resp.json["error"]["code"] == "not_found"


def test_comparison_and_hints(db, api, procurement):
    beta = procurement.suppliers[1]
    procurement.awarded_supplier = beta
    procurement.award_reason = "Lieferzeit"
    db.session.commit()
    body = api.get(f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/comparison").json
    assert [r["rank"] for r in body["rows"]] == [1, 2, None]
    assert body["best_supplier_ids"] == [procurement.suppliers[0].id]
    assert body["count_pending"] == 1
    assert body["award_hints"] == ["not_lowest"]
    assert body["hints_by_supplier"][str(procurement.suppliers[0].id)] == []
    assert Decimal(body["rows"][0]["delta_estimate_pct"]) == Decimal(-10)


def test_unusually_low_flag(db, api, procurement):
    procurement.suppliers[0].offer.price_cents = 50_000_00
    db.session.commit()
    row = api.get(f"/procurements/{procurement.id}/lots/{procurement.single_lot.id}/comparison").json["rows"][0]
    assert row["unusually_low"] is True
    assert {r["rule"] for r in row["low_reasons"]} == {"next_offer", "estimate"}


def test_documentation_needs_award(api, procurement):
    resp = api.get(f"/procurements/{procurement.id}/documentation.pdf")
    assert resp.status_code == 409 and resp.json["error"]["code"] == "not_awarded"


def test_documentation_signed_by_token_user(db, app, procurement, user):
    from app.routes.offers import render_documentation_html

    procurement.awarded_supplier = procurement.suppliers[0]
    db.session.commit()
    with app.test_request_context():
        html = render_documentation_html(procurement, exported_by=user)
    assert "Anna Admin" in html


# --- companies --------------------------------------------------------------

def test_companies(db, api, procurement):
    procurement.awarded_supplier = procurement.suppliers[0]
    procurement.awarded_at = date(2026, 12, 20)
    db.session.add(Company(name="Archiv GmbH", name_key="archiv gmbh", is_active=False))
    db.session.commit()
    items = api.get("/companies").json["items"]
    assert [c["name"] for c in items] == ["Alpha GmbH", "Beta AG", "Gamma KG"]
    assert items[0]["awards_won"] == 1 and items[0]["awarded_net_cents"] == 90_000_00
    assert [c["name"] for c in api.get("/companies?status=archived").json["items"]] == ["Archiv GmbH"]
    assert api.get("/companies?sort=won").json["items"][0]["name"] == "Alpha GmbH"

    alpha_id = items[0]["id"]
    detail = api.get(f"/companies/{alpha_id}").json
    assert [w["reference_no"] for w in detail["won"]] == ["VG.2026.1"]
    assert detail["won"][0]["price_gross_cents"] == 107_100_00
    beta = api.get(f"/companies/{items[1]['id']}").json
    assert beta["won"] == [] and beta["other"][0]["awarded_to_other"] is True


def test_company_404(api):
    assert api.get("/companies/999").status_code == 404


# --- spec and CLI -----------------------------------------------------------

def test_openapi_covers_every_route(app, client):
    spec = client.get("/api/v1/openapi.json").json  # no token needed
    documented = set(spec["paths"])
    routes = {
        (re.sub(r"<(?:int:)?(\w+)>", r"{\1}", r.rule.removeprefix("/api/v1")), m.lower())
        for r in app.url_map.iter_rules() if r.endpoint.startswith("api.")
        for m in r.methods - {"HEAD", "OPTIONS"}
    }
    assert routes == {(path, m) for path, ops in spec["paths"].items() for m in ops}
    assert {p for p, _ in routes} == documented


def test_cli_create_list_revoke(app, db, user):
    runner = app.test_cli_runner()
    result = runner.invoke(args=["token", "create", "anna", "--name", "MCP"])
    assert result.exit_code == 0, result.output
    plain = result.output.strip().splitlines()[-1]
    assert plain.startswith("pa_")
    prefix = plain.split("_")[1]
    assert prefix in runner.invoke(args=["token", "list"]).output
    assert runner.invoke(args=["token", "revoke", prefix]).exit_code == 0
    assert "revoked" in runner.invoke(args=["token", "list", "--user", "anna"]).output
    assert runner.invoke(args=["token", "create", "nobody", "--name", "x"]).exit_code != 0


def test_deleting_user_deletes_tokens(db, user, token):
    db.session.delete(user)
    db.session.commit()
    assert db.session.scalars(db.select(ApiToken)).all() == []
