"""A small client for the procurement app's JSON API. The MCP server only talks to the app
through this, so it needs no database access and the API's rules always apply."""

import httpx


class ApiError(Exception):
    """An error answer from the API: status, stable code, message and per-field messages."""

    def __init__(self, status: int, code: str, message: str, fields: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.fields = status, code, message, fields or {}

    def __str__(self) -> str:
        text = f"{self.message} (HTTP {self.status}, {self.code})"
        for field, messages in self.fields.items():
            text += f"\n- {field}: {' '.join(messages)}"
        return text


class ProcurementApi:
    def __init__(self, base_url: str, token: str, *, transport: httpx.BaseTransport | None = None,
                 timeout: float = 30.0):
        base_url = base_url.rstrip("/")
        if not base_url.endswith("/api/v1"):
            base_url += "/api/v1"
        self._http = httpx.Client(
            base_url=base_url, transport=transport, timeout=timeout,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )

    def request(self, method: str, path: str, *, params: dict | None = None, json: dict | None = None):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            resp = self._http.request(method, path, params=params, json=json)
        except httpx.HTTPError as e:
            raise ApiError(0, "connection_failed", f"Cannot reach the procurement app: {e}") from e
        if resp.status_code == 204:
            return None
        try:
            data = resp.json()
        except ValueError:
            raise ApiError(resp.status_code, "invalid_response", resp.text[:200] or "Empty response") from None
        if resp.is_error:
            err = data.get("error", {}) if isinstance(data, dict) else {}
            raise ApiError(resp.status_code, err.get("code", "error"), err.get("message", resp.reason_phrase),
                           err.get("fields"))
        return data

    def get(self, path: str, **params):
        return self.request("GET", path, params=params)

    def post(self, path: str, json: dict):
        return self.request("POST", path, json=json)

    def patch(self, path: str, json: dict):
        return self.request("PATCH", path, json=json)

    def put(self, path: str, json: dict):
        return self.request("PUT", path, json=json)

    def delete(self, path: str):
        return self.request("DELETE", path)

    def close(self) -> None:
        self._http.close()
