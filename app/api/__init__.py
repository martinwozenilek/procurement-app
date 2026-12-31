"""JSON API under /api/v1 (milestone 12: read 12a, write 12b), the base for a later MCP server.

Auth: `Authorization: Bearer <token>` (tokens from `flask token create`). The session cookie
is not accepted, so there is no CSRF on the API. Every route in this blueprint is protected by
`_require_token()`; the web's `require_login()` skips it.
"""

from flask import Blueprint, g, jsonify, request
from flask_babel import force_locale

from ..services.errors import ServiceError

bp = Blueprint("api", __name__, url_prefix="/api/v1")

# Reachable without a token (the spec only describes the API, it holds no data).
PUBLIC_ENDPOINTS = {"api.openapi"}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, fields: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.fields = status, code, message, fields


def json_error(status: int, code: str, message: str, fields: dict | None = None):
    """Error body: {"error": {"code", "message", "fields"?}}. Messages are English; `code` is stable."""
    body = {"code": code, "message": message}
    if fields:
        body["fields"] = fields
    response = jsonify(error=body)
    response.status_code = status
    if status == 401:
        response.headers["WWW-Authenticate"] = 'Bearer realm="api"'
    return response


@bp.errorhandler(ApiError)
def _api_error(e: ApiError):
    return json_error(e.status, e.code, e.message, e.fields)


@bp.errorhandler(ServiceError)
def _service_error(e: ServiceError):
    """Rule violations from app/services: 422 with field messages, or 409. Rendered in English."""
    with force_locale("en"):
        fields = {k: [str(m) for m in v] for k, v in getattr(e, "fields", {}).items()} or None
        return json_error(e.status, e.code, str(e.message), fields)


@bp.before_request
def _require_token():
    if request.endpoint in PUBLIC_ENDPOINTS:
        return None
    from ..services.tokens import verify_token

    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    row = verify_token(token.strip()) if scheme.lower() == "bearer" and token.strip() else None
    if row is None:
        return json_error(401, "unauthorized", "A valid API token is required (Authorization: Bearer <token>).")
    g.api_user = row.user
    g.api_token = row
    return None


@bp.after_request
def _no_store(response):
    response.headers.setdefault("Cache-Control", "no-store")
    return response


from . import lots, product_lines, views, writes  # noqa: E402,F401  (registers the routes)
