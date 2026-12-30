"""The MCP server (milestone 12c), run against the app in-process through the real JSON API."""

import asyncio
import json

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from app.models import Company
from app.services.tokens import create_token
from procurement_mcp.client import ProcurementApi
from procurement_mcp.server import build_server


@pytest.fixture
def mcp(app, db, user):
    _, token = create_token(user, "mcp")
    db.session.commit()
    api = ProcurementApi("http://app", token, transport=httpx.WSGITransport(app=app))
    return build_server(api)


def call(mcp, tool, **args):
    result = asyncio.run(mcp.call_tool(tool, args))
    assert not result.is_error, result.content
    if result.structured_content is not None:
        return result.structured_content.get("result", result.structured_content)
    return json.loads(result.content[0].text)


def test_tools_listed_without_deletes(mcp):
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {"list_procurements", "get_comparison", "create_procurement", "add_supplier", "record_offer",
            "set_award"} <= names
    assert not any("delete" in n for n in names)
    by_name = {t.name: t for t in asyncio.run(mcp.list_tools())}
    assert by_name["get_comparison"].annotations.read_only_hint is True
    assert by_name["set_award"].annotations.read_only_hint is False


def test_full_flow(mcp, db):
    assert call(mcp, "whoami")["username"] == "anna"
    prefix = call(mcp, "get_config")["reference_prefix_current_year"]
    p = call(mcp, "create_procurement", reference_no=prefix + "M1", title="Monitore", estimate_net_cents=10_000_00)
    pid = p["id"]
    db.session.add(Company(name="Gamma KG", name_key="gamma kg"))
    db.session.commit()
    gamma = call(mcp, "list_companies", q="gamma")["items"][0]
    a = call(mcp, "add_supplier", procurement_id=pid, name="Alpha GmbH", email="a@alpha.de")
    b = call(mcp, "add_supplier", procurement_id=pid, company_id=gamma["id"])
    call(mcp, "record_offer", procurement_id=pid, supplier_id=a["id"], status="received", price_net_cents=9_000_00)
    call(mcp, "record_offer", procurement_id=pid, supplier_id=b["id"], status="received", price_net_cents=9_500_00)

    comparison = call(mcp, "get_comparison", procurement_id=pid)
    assert comparison["best_supplier_ids"] == [a["id"]]
    assert comparison["hints_by_supplier"][str(b["id"])] == ["not_lowest"]

    award = call(mcp, "set_award", procurement_id=pid, supplier_id=b["id"], reason="Kürzere Lieferzeit")
    assert award["hints"] == ["not_lowest"] and award["award"]["supplier_id"] == b["id"]
    assert call(mcp, "list_procurements", award="awarded")["items"][0]["id"] == pid
    assert call(mcp, "remove_award", procurement_id=pid) == {"award_removed": True}


def test_api_rules_reach_the_model_as_tool_errors(mcp):
    prefix = call(mcp, "get_config")["reference_prefix_current_year"]
    pid = call(mcp, "create_procurement", reference_no=prefix + "M2", title="x")["id"]
    s = call(mcp, "add_supplier", procurement_id=pid, name="A")
    with pytest.raises(ToolError, match="price_net_cents"):
        asyncio.run(mcp.call_tool("record_offer", {"procurement_id": pid, "supplier_id": s["id"], "status": "received"}))
    with pytest.raises(ToolError, match="already in use"):
        asyncio.run(mcp.call_tool("create_procurement", {"reference_no": prefix + "M2", "title": "y"}))
    with pytest.raises(ToolError, match="either company_id"):
        asyncio.run(mcp.call_tool("add_supplier", {"procurement_id": pid}))


def test_bad_token(app):
    api = ProcurementApi("http://app", "pa_x_y", transport=httpx.WSGITransport(app=app))
    with pytest.raises(ToolError, match="401"):
        asyncio.run(build_server(api).call_tool("whoami", {}))


def test_base_url_gets_api_suffix():
    assert str(ProcurementApi("http://s:8000/", "t")._http.base_url) == "http://s:8000/api/v1/"
    assert str(ProcurementApi("http://s:8000/api/v1", "t")._http.base_url) == "http://s:8000/api/v1/"


def test_main_requires_config(monkeypatch):
    from procurement_mcp.server import main

    monkeypatch.delenv("PROCUREMENT_API_URL", raising=False)
    with pytest.raises(SystemExit):
        main([])
