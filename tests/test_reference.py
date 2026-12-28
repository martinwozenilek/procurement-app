"""app/services/reference.py: the REFERENCE_PREFIX template."""

import pytest

from app.services.reference import describe_format, normalise_template, reference_re, render_prefix


@pytest.mark.parametrize("template, expected", [
    ("VG", "VG.{year}."),          # old style: plain prefix
    ("VG.{year}.", "VG.{year}."),
    ("ITV-{year}/", "ITV-{year}/"),
    ("SCHUL-IT.", "SCHUL-IT."),    # no placeholder, ends with a separator: kept as is
])
def test_normalise_template(template, expected):
    assert normalise_template(template) == expected


@pytest.mark.parametrize("template", ["", "VG.{month}.", "VG.{year", "VG.{year:02}."])
def test_invalid_templates(template):
    with pytest.raises(ValueError):
        normalise_template(template)


def test_render_prefix_upper_cases():
    assert render_prefix("vg.{year}.", 2026) == "VG.2026."
    assert render_prefix("itv", 2027) == "ITV.2027."


@pytest.mark.parametrize("template, valid, invalid", [
    ("VG.{year}.", ["VG.2026.114S", "VG.2025.A-12"], ["VG.26.1", "VG.2026.", "XVG.2026.1", "VG-2026-1"]),
    ("ITV-{year}/", ["ITV-2026/7"], ["ITV.2026.7", "ITV-2026/"]),
    ("{year}/IT/", ["2026/IT/9"], ["2026/IT", "IT/2026/9"]),
    ("A.B.", ["A.B.1"], ["AXB.1", "A.B.2026.1-"]),  # dots are literal
])
def test_reference_re(template, valid, invalid):
    pattern = reference_re(template)
    assert all(pattern.match(r) for r in valid)
    assert not any(pattern.match(r) for r in invalid)


def test_describe_format():
    assert describe_format("ITV-{year}/", {"year": "Jahr"}, "ID") == "ITV-Jahr/ID"
