"""App configuration.

Secrets and machine-specific values can be overridden in instance/config.py
(not checked in), which is loaded after this file.
"""

import os


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "sqlite:///procurement.db"  # relative to instance/
    )

    # i18n
    LANGUAGES = ["de", "en"]
    BABEL_DEFAULT_LOCALE = "de"
    BABEL_DEFAULT_TIMEZONE = "Europe/Berlin"
    CURRENCY = "EUR"

    # Procurement defaults
    DEFAULT_VAT_RATE = "19.00"
    # Reference numbers are <prefix><ID>, e.g. VG.2026.114S. The prefix is a template;
    # {year} stands for a four-digit year (e.g. "VG.{year}.", "ITV-{year}/"). A plain
    # value like "VG" means "VG.{year}.". The new procurement form is pre-filled with the
    # prefix for the current year. See app/services/reference.py.
    REFERENCE_PREFIX = "VG.{year}."
    # § 12 (2) UVgO: in principle at least three suppliers are asked for an offer.
    # Steps 2 and 3 show a hint below this number (only a hint, nothing is blocked).
    MIN_SUPPLIERS = 3
    # Letterhead of the procurement documentation PDF, e.g. "Landkreis Muster – Schul-IT".
    # Set it in instance/config.py; left empty, the PDF has no letterhead line.
    ORGANISATION_NAME = ""

    # Comparison: "unusually low" flag (percent)
    UNUSUALLY_LOW_VS_NEXT_PCT = 20
    UNUSUALLY_LOW_VS_ESTIMATE_PCT = 20

    # Comparison: colours for "Δ to estimate" (percent)
    # green: Δ <= DELTA_GREEN_MAX_PCT, yellow: <= DELTA_YELLOW_MAX_PCT, red: above
    DELTA_GREEN_MAX_PCT = 0
    DELTA_YELLOW_MAX_PCT = 10


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = "test"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WTF_CSRF_ENABLED = False
