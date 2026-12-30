"""Strict JSON input for the write endpoints: unknown fields and wrong types are rejected (422),
so a client (or an MCP tool call) learns about a typo instead of it being ignored."""

from datetime import date
from decimal import Decimal, InvalidOperation

from flask import request

from . import ApiError


def body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_json", "The request body must be a JSON object (Content-Type: application/json).")
    return data


class Reader:
    """Reads typed fields from a JSON object and collects the errors."""

    def __init__(self, data: dict, allowed: set[str]):
        self.data = data
        self.errors: dict[str, list[str]] = {}
        for key in data.keys() - allowed:
            self.errors[key] = ["Unknown field."]

    def has(self, key: str) -> bool:
        return key in self.data

    def _fail(self, key: str, message: str):
        self.errors.setdefault(key, []).append(message)
        return None

    def required(self, *keys: str) -> None:
        for key in keys:
            if key not in self.data:
                self._fail(key, "This field is required.")

    def str(self, key: str, default: str | None = None) -> str | None:
        value = self.data.get(key, default)
        if value is None:
            return default
        if not isinstance(value, str):
            return self._fail(key, "Must be a string.")
        return value

    def int(self, key: str, default: int | None = None, nullable: bool = False) -> int | None:
        if key not in self.data:
            return default
        value = self.data[key]
        if value is None and nullable:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            return self._fail(key, "Must be an integer.")
        return value

    def decimal(self, key: str, default: Decimal | None = None) -> Decimal | None:
        if key not in self.data:
            return default
        value = self.data[key]
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            return self._fail(key, 'Must be a decimal number, e.g. "19.00".')
        try:
            result = Decimal(str(value))
        except InvalidOperation:
            return self._fail(key, 'Must be a decimal number, e.g. "19.00".')
        if not result.is_finite() or result.as_tuple().exponent < -2:
            return self._fail(key, "At most two decimal places.")
        return result

    def date(self, key: str, default: date | None = None) -> date | None:
        if key not in self.data:
            return default
        value = self.data[key]
        if value is None:
            return None
        try:
            return date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else self._fail(
                key, "Must be a date (YYYY-MM-DD).")
        except ValueError:
            return self._fail(key, "Must be a date (YYYY-MM-DD).")

    def int_list(self, key: str, default: list[int] | None = None) -> list[int] | None:
        if key not in self.data:
            return default
        value = self.data[key]
        if not isinstance(value, list) or any(isinstance(v, bool) or not isinstance(v, int) for v in value):
            return self._fail(key, "Must be a list of integers.")
        return value

    def bool(self, key: str, default: bool | None = None) -> bool | None:
        if key not in self.data:
            return default
        value = self.data[key]
        if not isinstance(value, bool):
            return self._fail(key, "Must be true or false.")
        return value

    def check(self) -> None:
        if self.errors:
            raise ApiError(422, "validation_failed", next(iter(self.errors.values()))[0], self.errors)
