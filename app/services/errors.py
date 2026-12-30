"""Errors the services raise. Web routes show them as form errors or flash messages; the API
turns them into JSON (422 / 409). Messages are lazy translations, so each caller renders them
in its own locale."""


class ServiceError(Exception):
    status = 400
    code = "error"

    def __init__(self, message, code: str | None = None):
        super().__init__(str(message))
        self.message = message
        if code:
            self.code = code


class ValidationFailed(ServiceError):
    """One or more fields are invalid. `fields` maps a field name to its messages."""

    status = 422
    code = "validation_failed"

    def __init__(self, fields: dict[str, list], code: str | None = None):
        first = next(iter(fields.values()))[0] if fields else ""
        super().__init__(first, code)
        self.fields = fields


class Conflict(ServiceError):
    """The change contradicts the current state (e.g. deleting a company that has suppliers)."""

    status = 409
    code = "conflict"


def add_error(errors: dict[str, list], field: str, message) -> None:
    errors.setdefault(field, []).append(message)


def raise_if(errors: dict[str, list]) -> None:
    if errors:
        raise ValidationFailed(errors)
