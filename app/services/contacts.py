"""Name and contact details shared by a procurement's supplier and a directory company."""

import re

from flask_babel import lazy_gettext as _l

from .errors import add_error

CONTACT_FIELDS = ("name", "address", "contact_person", "email", "phone")
MAX_LENGTHS = {"name": 255, "contact_person": 255, "email": 255, "phone": 64}
# Deliberately loose: one @, something on both sides, a dot in the domain.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_contact(fields: dict) -> dict:
    """Trimmed strings for every contact field (missing → ""); the name's inner spaces collapsed."""
    data = {f: (fields.get(f) or "").strip() for f in CONTACT_FIELDS}
    data["name"] = " ".join(data["name"].split())
    return data


def validate_contact(data: dict, errors: dict) -> None:
    if not data["name"]:
        add_error(errors, "name", _l("This field is required."))
    for field, limit in MAX_LENGTHS.items():
        if len(data[field]) > limit:
            add_error(errors, field, _l("At most %(max)s characters.", max=limit))
    if data["email"] and not EMAIL_RE.match(data["email"]):
        add_error(errors, "email", _l("Not a valid email address."))
