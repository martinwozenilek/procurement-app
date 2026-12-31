"""MCP server for the procurement app (milestone 12c).

Every tool is one call to the app's JSON API, made with the user's API token, so the app's
rules apply unchanged (reference number format, award only for received offers, a reason when
the offer is not the lowest or is unusually low, ...). There are no delete tools on purpose.

Configuration (environment):
    PROCUREMENT_API_URL    e.g. http://server:8000  (the /api/v1 suffix is added)
    PROCUREMENT_API_TOKEN  a token from `flask token create USER --name ..`
"""

import argparse
import os
import sys
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .client import ApiError, ProcurementApi

INSTRUCTIONS = """\
Tools for the procurement app (Vergaben) of a German public-sector IT department. Every
procurement uses the Verhandlungsvergabe ohne Teilnahmewettbewerb (§ 12 Abs. 2 UVgO): ask
suppliers for offers, compare them, award one.

Units: all money is in integer CENTS and NET (without VAT) unless a field says gross,
e.g. 1.234,56 € = 123456. vat_rate is a percentage like "19.00". Dates are YYYY-MM-DD.

Typical flow: create_procurement → add_supplier (several; § 12 Abs. 2 UVgO asks for in
principle at least three) → record_offer for each → get_comparison → set_award.
Before set_award, read hints_by_supplier from get_comparison: if it lists not_lowest or
unusually_low for the chosen supplier, a reason is required.

Lots (Lose): every procurement has at least one lot; one created without has_lots has exactly
one, and lot_id can then be left out of the offer, comparison and award tools. With several
lots each lot has its own estimate, offers, comparison and award: pass lot_id (from
get_procurement → lots). Suppliers belong to the procurement and are asked for some lots
(lot_ids; default all). The documentation PDF needs every lot awarded. Ask the user for the reason;
never invent one. An "unusually low" flag means the offer must be checked (§ 44 UVgO).
Confirm with the user before changing data.

Product lines (Produktbereiche, e.g. "Netzwerk") group directory companies and procurements.
A procurement's product lines and those of its suppliers' companies are independent.
product_line_ids always replaces the whole set; leave it out to keep the current links.
Filter lists with product_line=<id> or "none" (without product line).
"""

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
IDEMPOTENT_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                   open_world_hint=False)

Cents = Annotated[int, Field(ge=0, description="Integer cents, net. 1.234,56 € = 123456")]
Id = Annotated[int, Field(ge=1)]
Limit = Annotated[int, Field(ge=1, le=200, description="Page size")]
Offset = Annotated[int, Field(ge=0, description="Items to skip")]
ProductLineFilter = Annotated[
    int | Literal["none"] | None,
    Field(description='A product line ID from list_product_lines, or "none" for items without product line'),
]
ProductLineIds = Annotated[
    list[int] | None,
    Field(description="Product line IDs; replaces the whole set ([] removes all). Omit to keep the current links"),
]


def _drop_none(**fields) -> dict:
    return {k: v for k, v in fields.items() if v is not None}


LotId = Annotated[int | None, Field(ge=1, description="Lot ID from get_procurement → lots; "
                                                     "may be left out when the procurement has one lot")]
LotIds = Annotated[list[int] | None, Field(description="Lot IDs the supplier is asked for (default: all lots)")]


def build_server(api: ProcurementApi) -> MCPServer:
    mcp = MCPServer(name="procurement-app", title="Procurement app (Vergaben)", instructions=INSTRUCTIONS,
                    version="0.1.0")

    def call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ApiError as e:
            raise ToolError(str(e)) from None

    def lot_path(procurement_id: int, lot_id: int | None) -> str:
        """/procurements/<id>/lots/<lot_id>; without lot_id the procurement's only lot."""
        if lot_id is None:
            lots = call(api.get, f"/procurements/{procurement_id}/lots")["items"]
            if len(lots) != 1:
                raise ToolError(f"This procurement has {len(lots)} lots: give lot_id "
                                f"({', '.join(f'{x['id']} = lot {x['number']}' for x in lots)}).")
            lot_id = lots[0]["id"]
        return f"/procurements/{procurement_id}/lots/{lot_id}"

    # --- reading ---------------------------------------------------------------

    @mcp.tool(annotations=READ)
    def whoami() -> dict:
        """The app user this server acts as (the owner of the API token)."""
        return call(api.get, "/me")

    @mcp.tool(annotations=READ)
    def get_config() -> dict:
        """App settings: reference number prefix (reference_prefix_current_year, e.g. "VG.2026."),
        default VAT rate, minimum number of suppliers, thresholds of the unusually-low flag."""
        return call(api.get, "/config")

    @mcp.tool(annotations=READ)
    def list_procurements(
        award: Literal["all", "open", "partial", "awarded"] = "all",
        offers: Literal["any", "none", "partial"] = "any",
        mine: bool = False,
        q: Annotated[str | None, Field(description="Substring of reference no. or title")] = None,
        product_line: ProductLineFilter = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict:
        """List procurements, newest first. award=open: not every lot awarded yet (includes
        partial); partial: some lots awarded; awarded: all lots. offers=none: no offer
        received; partial: some received, others pending. mine: created by the token user."""
        return call(api.get, "/procurements", award=award, offers=offers, mine=int(mine), q=q,
                    product_line=product_line, limit=limit, offset=offset)

    @mcp.tool(annotations=READ)
    def get_procurement(procurement_id: Id) -> dict:
        """A procurement with its lots (estimate and award each) and its suppliers (with the lots
        they are asked for and their offer per lot: pending, received, no_offer)."""
        return call(api.get, f"/procurements/{procurement_id}")

    @mcp.tool(annotations=READ)
    def get_comparison(procurement_id: Id, lot_id: LotId = None) -> dict:
        """The price comparison of one lot exactly as the app shows it: ranks (ties share a rank),
        best offer, unusually-low flags with reasons, difference to the estimate, and award hints.
        hints_by_supplier tells for each received offer whether awarding it needs a reason."""
        return call(api.get, lot_path(procurement_id, lot_id) + "/comparison")

    @mcp.tool(annotations=READ)
    def list_companies(
        q: Annotated[str | None, Field(description="Substring of the name")] = None,
        status: Literal["active", "archived", "all"] = "active",
        sort: Literal["name", "won"] = "name",
        product_line: ProductLineFilter = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict:
        """The shared supplier directory, with awards won and awarded net value per company."""
        return call(api.get, "/companies", q=q, status=status, sort=sort, product_line=product_line,
                    limit=limit, offset=offset)

    @mcp.tool(annotations=READ)
    def get_company(company_id: Id) -> dict:
        """A directory company with the procurements it won and the others it took part in."""
        return call(api.get, f"/companies/{company_id}")

    @mcp.tool(annotations=READ)
    def list_product_lines(
        q: Annotated[str | None, Field(description="Substring of the title")] = None,
        status: Literal["active", "archived", "all"] = "active",
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict:
        """Product lines (Produktbereiche) with the number of linked companies and procurements."""
        return call(api.get, "/product-lines", q=q, status=status, limit=limit, offset=offset)

    @mcp.tool(annotations=READ)
    def get_product_line(product_line_id: Id) -> dict:
        """A product line with its linked directory companies and procurements."""
        return call(api.get, f"/product-lines/{product_line_id}")

    # --- writing (no deletes) ----------------------------------------------------

    @mcp.tool(annotations=WRITE)
    def create_procurement(
        reference_no: Annotated[str, Field(description="Prefix from get_config plus an ID, e.g. VG.2026.115")],
        title: str,
        description: str = "",
        estimate_net_cents: Cents = 0,
        vat_rate: Annotated[str | None, Field(description='e.g. "19.00"; default from get_config')] = None,
        product_line_ids: ProductLineIds = None,
        has_lots: Annotated[bool, Field(description="Several lots; then set titles and estimates with update_lot")] = False,
        lot_count: Annotated[int | None, Field(ge=2, le=50, description="Number of lots with has_lots (default 2)")] = None,
    ) -> dict:
        """Create a procurement (step 1). The reference number must be unique. Without lots
        estimate_net_cents is its estimate; with lots each lot gets its own (update_lot)."""
        payload = _drop_none(reference_no=reference_no, title=title, description=description,
                             vat_rate=vat_rate, product_line_ids=product_line_ids)
        if has_lots:
            payload |= _drop_none(has_lots=True, lot_count=lot_count)
        else:
            payload["estimate_net_cents"] = estimate_net_cents
        return call(api.post, "/procurements", payload)

    @mcp.tool(annotations=IDEMPOTENT_WRITE)
    def update_procurement(
        procurement_id: Id,
        reference_no: str | None = None,
        title: str | None = None,
        description: str | None = None,
        estimate_net_cents: Cents | None = None,
        vat_rate: str | None = None,
        product_line_ids: ProductLineIds = None,
        has_lots: Annotated[bool | None, Field(description="true switches lots on (current data becomes lot 1); "
                                                         "false needs a single lot left")] = None,
        lot_count: Annotated[int | None, Field(ge=2, le=50, description="Lots when switching on (default 2)")] = None,
    ) -> dict:
        """Change a procurement's general data or its product lines. Only the fields given are
        changed. estimate_net_cents only without lots (with lots use update_lot)."""
        changes = _drop_none(reference_no=reference_no, title=title, description=description,
                             estimate_net_cents=estimate_net_cents, vat_rate=vat_rate,
                             product_line_ids=product_line_ids, has_lots=has_lots, lot_count=lot_count)
        if not changes:
            raise ToolError("Nothing to change: give at least one field.")
        return call(api.patch, f"/procurements/{procurement_id}", changes)

    @mcp.tool(annotations=WRITE)
    def add_supplier(
        procurement_id: Id,
        company_id: Annotated[int | None, Field(description="Copy this directory company (preferred)")] = None,
        name: Annotated[str | None, Field(description="Or type in a new supplier")] = None,
        address: str | None = None,
        contact_person: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        lot_ids: LotIds = None,
    ) -> dict:
        """Add a supplier to be asked for an offer (step 2): either company_id from
        list_companies, or a name with contact details. A typed name that is already in the
        directory reuses that company. Search list_companies first to avoid duplicates.
        With lots, lot_ids says which lots it is asked for (default all)."""
        contact = _drop_none(name=name, address=address, contact_person=contact_person, email=email, phone=phone)
        if (company_id is None) == (not contact):
            raise ToolError("Give either company_id or the supplier's name (and contact details), not both.")
        payload = {"company_id": company_id} if company_id is not None else contact
        if lot_ids is not None:
            payload["lot_ids"] = lot_ids
        return call(api.post, f"/procurements/{procurement_id}/suppliers", payload)

    @mcp.tool(annotations=IDEMPOTENT_WRITE)
    def update_supplier(
        procurement_id: Id,
        supplier_id: Id,
        name: str | None = None,
        address: str | None = None,
        contact_person: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        update_company: Annotated[bool, Field(description="Also change the directory entry")] = False,
        lot_ids: Annotated[list[int] | None, Field(description="Replaces the lots it is asked for; its offers "
                                                              "(and won awards) for lots it leaves are deleted")] = None,
    ) -> dict:
        """Change a supplier's details in this procurement, or the lots it is asked for. The
        directory entry stays unchanged unless update_company is true."""
        changes = _drop_none(name=name, address=address, contact_person=contact_person, email=email, phone=phone,
                             lot_ids=lot_ids)
        if not changes:
            raise ToolError("Nothing to change: give at least one field.")
        return call(api.patch, f"/procurements/{procurement_id}/suppliers/{supplier_id}",
                    {**changes, "update_company": update_company})

    @mcp.tool(annotations=IDEMPOTENT_WRITE)
    def record_offer(
        procurement_id: Id,
        supplier_id: Id,
        status: Literal["received", "no_offer", "pending"],
        lot_id: LotId = None,
        price_net_cents: Annotated[Cents | None, Field(description="Required for received")] = None,
        received_at: Annotated[str | None, Field(description="YYYY-MM-DD")] = None,
        notes: str = "",
    ) -> dict:
        """Record one supplier's offer for a lot (step 3). received needs the NET price in cents;
        no_offer = the supplier declined; pending deletes the offer. If the awarded supplier's
        offer is no longer received, the lot's award is removed (award_removed: true)."""
        return call(api.put, lot_path(procurement_id, lot_id) + f"/offers/{supplier_id}", _drop_none(
            status=status, price_net_cents=price_net_cents, received_at=received_at, notes=notes))

    @mcp.tool(annotations=IDEMPOTENT_WRITE)
    def set_award(
        procurement_id: Id,
        supplier_id: Id,
        lot_id: LotId = None,
        reason: Annotated[str, Field(description="Required if get_comparison lists hints for this supplier; "
                                                 "ask the user, do not invent it")] = "",
        awarded_at: Annotated[str | None, Field(description="YYYY-MM-DD, default today")] = None,
    ) -> dict:
        """Award a lot to a supplier asked for it with a received offer. Returns the award, its
        hints (not_lowest, unusually_low) and the procurement's award_state. Once every lot is
        awarded the documentation PDF can be exported in the app."""
        return call(api.put, lot_path(procurement_id, lot_id) + "/award",
                    _drop_none(supplier_id=supplier_id, reason=reason, awarded_at=awarded_at))

    @mcp.tool(annotations=IDEMPOTENT_WRITE)
    def remove_award(procurement_id: Id, lot_id: LotId = None) -> dict:
        """Clear a lot's award, its date and its reason."""
        return call(api.delete, lot_path(procurement_id, lot_id) + "/award")

    @mcp.tool(annotations=WRITE)
    def add_lot(
        procurement_id: Id,
        title: str = "",
        description: str = "",
        estimate_net_cents: Cents = 0,
    ) -> dict:
        """Append a lot to a procurement with lots (switch lots on with update_procurement
        has_lots first). The new lot is offered to every supplier."""
        return call(api.post, f"/procurements/{procurement_id}/lots",
                    {"title": title, "description": description, "estimate_net_cents": estimate_net_cents})

    @mcp.tool(annotations=IDEMPOTENT_WRITE)
    def update_lot(
        procurement_id: Id,
        lot_id: Id,
        title: str | None = None,
        description: str | None = None,
        estimate_net_cents: Cents | None = None,
    ) -> dict:
        """Change a lot's title, description or net estimate (cents)."""
        changes = _drop_none(title=title, description=description, estimate_net_cents=estimate_net_cents)
        if not changes:
            raise ToolError("Nothing to change: give at least one field.")
        return call(api.patch, f"/procurements/{procurement_id}/lots/{lot_id}", changes)

    @mcp.tool(annotations=WRITE)
    def create_company(
        name: str,
        address: str = "",
        contact_person: str = "",
        email: str = "",
        phone: str = "",
        product_line_ids: ProductLineIds = None,
    ) -> dict:
        """Add a company to the supplier directory (names are unique, ignoring case and spaces)."""
        return call(api.post, "/companies", _drop_none(name=name, address=address, contact_person=contact_person,
                                                       email=email, phone=phone, product_line_ids=product_line_ids))

    @mcp.tool(annotations=IDEMPOTENT_WRITE)
    def update_company(
        company_id: Id,
        name: str | None = None,
        address: str | None = None,
        contact_person: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        is_active: Annotated[bool | None, Field(description="false archives the company")] = None,
        product_line_ids: ProductLineIds = None,
    ) -> dict:
        """Change a directory entry or its product lines. Suppliers in existing procurements keep
        their own copy."""
        changes = _drop_none(name=name, address=address, contact_person=contact_person, email=email, phone=phone,
                             is_active=is_active, product_line_ids=product_line_ids)
        if not changes:
            raise ToolError("Nothing to change: give at least one field.")
        return call(api.patch, f"/companies/{company_id}", changes)

    @mcp.tool(annotations=WRITE)
    def create_product_line(
        title: Annotated[str, Field(description="Unique, ignoring case and spaces")],
        description: str = "",
    ) -> dict:
        """Create a product line. Assign it with product_line_ids on the procurement and company tools."""
        return call(api.post, "/product-lines", {"title": title, "description": description})

    @mcp.tool(annotations=IDEMPOTENT_WRITE)
    def update_product_line(
        product_line_id: Id,
        title: str | None = None,
        description: str | None = None,
        is_active: Annotated[bool | None, Field(description="false archives it; existing links stay")] = None,
    ) -> dict:
        """Change a product line's title or description, or archive / reactivate it."""
        changes = _drop_none(title=title, description=description, is_active=is_active)
        if not changes:
            raise ToolError("Nothing to change: give at least one field.")
        return call(api.patch, f"/product-lines/{product_line_id}", changes)

    # --- resources -------------------------------------------------------------

    @mcp.resource("procurement://openapi", name="openapi", mime_type="application/json",
                  description="The app's OpenAPI 3.1 spec")
    def openapi() -> dict:
        return call(api.get, "/openapi.json")

    @mcp.resource("procurement://procurements/{procurement_id}", name="procurement", mime_type="application/json",
                  description="A procurement with suppliers, offers and award")
    def procurement_resource(procurement_id: str) -> dict:
        return call(api.get, f"/procurements/{int(procurement_id)}")

    return mcp


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="procurement-mcp", description="MCP server for the procurement app")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1", help="streamable-http only (default: localhost)")
    parser.add_argument("--port", type=int, default=8765, help="streamable-http only")
    args = parser.parse_args(argv)

    url, token = os.environ.get("PROCUREMENT_API_URL"), os.environ.get("PROCUREMENT_API_TOKEN")
    if not url or not token:
        sys.exit("Set PROCUREMENT_API_URL (e.g. http://server:8000) and PROCUREMENT_API_TOKEN.")
    server = build_server(ProcurementApi(url, token))
    if args.transport == "stdio":
        server.run("stdio")
    else:
        # No auth of its own: anyone who can reach this port acts as the token's user.
        server.run("streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
