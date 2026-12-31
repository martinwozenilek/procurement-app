"""Lots in the JSON API and the MCP server (milestone 14c)."""

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from tests.test_api_write import api  # noqa: F401  (fixture)
from tests.test_mcp import call, mcp  # noqa: F401  (fixture)


def make(api, **extra):
    resp = api.post("/procurements", {"reference_no": "VG.2026.L1", "title": "Lose", **extra})
    assert resp.status_code == 201, resp.json
    return resp.json


def test_create_with_lots_and_edit(api):
    p = make(api, has_lots=True, lot_count=3)
    assert p["has_lots"] is True and p["lot_count"] == 3 and p["award_state"] == "open"
    lots = api.get(f"/procurements/{p['id']}/lots").json["items"]
    assert [x["number"] for x in lots] == [1, 2, 3]
    resp = api.patch(f"/procurements/{p['id']}/lots/{lots[0]['id']}", {"title": "Laptops", "estimate_net_cents": 500})
    assert resp.status_code == 200 and resp.json["title"] == "Laptops" and resp.json["estimate_net_cents"] == 500
    new = api.post(f"/procurements/{p['id']}/lots", {"title": "Drucker"})
    assert new.status_code == 201 and new.json["number"] == 4
    assert api.delete(f"/procurements/{p['id']}/lots/{lots[2]['id']}").status_code in (200, 204)
    assert [x["number"] for x in api.get(f"/procurements/{p['id']}/lots").json["items"]] == [1, 2, 3]


def test_estimate_rejected_with_lots(api):
    resp = api.post("/procurements", {"reference_no": "VG.2026.L2", "title": "x", "has_lots": True,
                                      "estimate_net_cents": 5})
    assert resp.status_code == 422


def test_supplier_lots_offers_award(api):
    p = make(api, has_lots=True, lot_count=2)
    pid = p["id"]
    l1, l2 = (x["id"] for x in api.get(f"/procurements/{pid}/lots").json["items"])
    a = api.post(f"/procurements/{pid}/suppliers", {"name": "Alpha GmbH", "lot_ids": [l1]}).json
    b = api.post(f"/procurements/{pid}/suppliers", {"name": "Beta AG"}).json
    assert a["lot_ids"] == [l1] and sorted(b["lot_ids"]) == [l1, l2]
    # Alpha is not asked for lot 2
    assert api.put(f"/procurements/{pid}/lots/{l2}/offers/{a['id']}",
                   {"status": "received", "price_net_cents": 100}).status_code == 422
    for lot in (l1, l2):
        assert api.put(f"/procurements/{pid}/lots/{lot}/offers/{b['id']}",
                       {"status": "received", "price_net_cents": 200}).status_code == 200
    comp = api.get(f"/procurements/{pid}/lots/{l1}/comparison").json
    assert comp["best_supplier_ids"] == [b["id"]]
    resp = api.put(f"/procurements/{pid}/lots/{l1}/award", {"supplier_id": b["id"]})
    assert resp.status_code == 200 and resp.json["award_state"] == "partial"
    assert api.get(f"/procurements/{pid}/documentation.pdf").status_code == 409
    assert api.get("/procurements?award=partial").json["total"] == 1
    resp = api.patch(f"/procurements/{pid}/suppliers/{b['id']}", {"lot_ids": [l2]})
    assert resp.status_code == 200 and resp.json["awards_removed_lot_ids"] == [l1]


def test_mcp_lots(mcp, db):  # noqa: F811
    p = call(mcp, "create_procurement", reference_no="VG.2026.M9", title="Lose", has_lots=True, lot_count=2)
    lots = call(mcp, "get_procurement", procurement_id=p["id"])["lots"]
    call(mcp, "update_lot", procurement_id=p["id"], lot_id=lots[1]["id"], title="Drucker")
    s = call(mcp, "add_supplier", procurement_id=p["id"], name="Alpha GmbH")
    call(mcp, "record_offer", procurement_id=p["id"], supplier_id=s["id"], lot_id=lots[1]["id"],
         status="received", price_net_cents=100)
    assert call(mcp, "set_award", procurement_id=p["id"], supplier_id=s["id"],
                lot_id=lots[1]["id"])["award_state"] == "partial"
    with pytest.raises(ToolError, match="lot_id"):
        asyncio_call = __import__("asyncio").run(mcp.call_tool("get_comparison", {"procurement_id": p["id"]}))
        if asyncio_call.is_error:
            raise ToolError(asyncio_call.content[0].text)


def test_award_total_in_detail(api):
    p = make(api)
    lot = api.get(f"/procurements/{p['id']}/lots").json["items"][0]["id"]
    s = api.post(f"/procurements/{p['id']}/suppliers", {"name": "Alpha GmbH"}).json
    api.put(f"/procurements/{p['id']}/lots/{lot}/offers/{s['id']}", {"status": "received", "price_net_cents": 100})
    api.put(f"/procurements/{p['id']}/lots/{lot}/award", {"supplier_id": s["id"]})
    total = api.get(f"/procurements/{p['id']}").json["award_total"]
    assert total["awarded_net_cents"] == 100 and total["lots_awarded"] == 1 and total["delta_net_cents"] == 100
