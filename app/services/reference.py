"""Reference numbers: <prefix><ID>, where the prefix comes from the REFERENCE_PREFIX template.

The template may contain the placeholder {year} (four digits), e.g. "VG.{year}." or
"ITV-{year}/". A template without placeholders and without a trailing separator, such
as the older "ITV", means "ITV.{year}." for compatibility.
The ID is letters and digits, with single hyphens inside (e.g. 114S, A-12).
Pure standard library, so it can be used from config checks, forms and the CLI.
"""

import re
import string

PLACEHOLDERS = {"year": r"\d{4}"}
_ID_RE = r"[A-Z0-9]+(?:-[A-Z0-9]+)*"


def normalise_template(template: str) -> str:
    """Apply the compatibility rule and check the placeholders. Raises ValueError."""
    template = (template or "").strip()
    if not template:
        raise ValueError("REFERENCE_PREFIX must not be empty")
    fields = _fields(template)
    if not fields and template[-1].isalnum():
        template = f"{template}.{{year}}."
        fields = ["year"]
    unknown = sorted(set(fields) - PLACEHOLDERS.keys())
    if unknown:
        raise ValueError(f"REFERENCE_PREFIX: unknown placeholder(s) {unknown}; allowed: {sorted(PLACEHOLDERS)}")
    return template


def _fields(template: str) -> list[str]:
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as exc:  # e.g. an unmatched "{"
        raise ValueError(f"REFERENCE_PREFIX: {exc}") from None
    for _, field, spec, conv in parsed:
        if field is not None and (spec or conv):
            raise ValueError("REFERENCE_PREFIX: placeholders take no format spec, use e.g. {year}")
    return [field for _, field, _, _ in parsed if field is not None]


def render_prefix(template: str, year: int) -> str:
    """The prefix for a given year, upper-cased, e.g. "VG.2026."."""
    return normalise_template(template).format(year=f"{year:04d}").upper()


def reference_re(template: str) -> re.Pattern:
    """Pattern a full (upper-cased) reference number must match."""
    parts = []
    for literal, field, _, _ in string.Formatter().parse(normalise_template(template)):
        parts.append(re.escape(literal.upper()))
        if field is not None:
            parts.append(PLACEHOLDERS[field])
    return re.compile(rf"^{''.join(parts)}{_ID_RE}$")


def describe_format(template: str, labels: dict[str, str], id_label: str) -> str:
    """Human-readable format, e.g. "VG.year.ID" with labels={"year": "year"}."""
    out = []
    for literal, field, _, _ in string.Formatter().parse(normalise_template(template)):
        out.append(literal.upper())
        if field is not None:
            out.append(labels.get(field, field))
    return "".join(out) + id_label
