# procurement-mcp

MCP server for the procurement app. Every tool is one call to the app's JSON API (`/api/v1`) with your API token, so the app's rules apply unchanged. It needs no database access and has no delete tools.

## Setup

1. On the app server, create a token for yourself: `uv run flask token create anna --name "MCP Laptop"`.
2. Configure your MCP client to start the server over stdio, e.g. Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "procurement-app": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/martinwozenilek/procurement-app#subdirectory=mcp-server", "procurement-mcp"],
      "env": {
        "PROCUREMENT_API_URL": "http://server:8000",
        "PROCUREMENT_API_TOKEN": "pa_..."
      }
    }
  }
}
```

From a checkout of the repo, `uv run procurement-mcp` (in the repo root) does the same.

## Tools

Read: `whoami`, `get_config`, `list_procurements`, `get_procurement`, `get_comparison`, `list_companies`, `get_company`.
Write: `create_procurement`, `update_procurement`, `add_supplier`, `update_supplier`, `record_offer`, `set_award`, `remove_award`, `add_lot`, `update_lot`, `create_company`, `update_company`.
Resources: `procurement://openapi`, `procurement://procurements/{id}`.

Lots: `get_comparison`, `record_offer`, `set_award` and `remove_award` take an optional `lot_id`; it may be left out when the procurement has one lot. Suppliers take `lot_ids`.

Money is in integer cents, net. API errors (e.g. a missing award reason) come back as tool errors with the per-field messages.

## HTTP transport

`procurement-mcp --transport streamable-http [--host 127.0.0.1] [--port 8765]` serves MCP at `/mcp`. It has no authentication of its own: everyone who can reach the port acts as the token's user. Keep it on localhost.
