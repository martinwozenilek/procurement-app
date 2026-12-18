"""Locale selection and locale-aware Jinja filters for money and percent."""

from decimal import Decimal

from babel.numbers import format_currency, format_decimal, format_percent
from flask import current_app, request
from flask_babel import get_locale
from flask_login import current_user


def select_locale() -> str:
    languages = current_app.config["LANGUAGES"]
    if current_user and current_user.is_authenticated and current_user.language in languages:
        return current_user.language
    return request.accept_languages.best_match(languages) or current_app.config[
        "BABEL_DEFAULT_LOCALE"
    ]


def money(cents: int | None) -> str:
    """Format integer cents as currency, e.g. 1.234,56 € (de) / €1,234.56 (en)."""
    if cents is None:
        return "–"
    amount = Decimal(cents) / 100
    return format_currency(amount, current_app.config["CURRENCY"], locale=str(get_locale()))


def percent(value: float | Decimal | None, signed: bool = False) -> str:
    """Format a percentage given in percent units (19 -> "19 %" / "19%")."""
    if value is None:
        return "–"
    # Round to one decimal, then use the locale's own pattern ("19 %" vs "19%").
    fraction = (Decimal(str(value)).quantize(Decimal("0.1")) / 100).normalize()
    text = format_percent(fraction, locale=str(get_locale()), decimal_quantization=False)
    if signed and value > 0:
        text = "+" + text
    return text


def number(value: float | Decimal | None) -> str:
    if value is None:
        return "–"
    return format_decimal(value, locale=str(get_locale()))


def init_app(app) -> None:
    app.add_template_filter(money, "money")
    app.add_template_filter(percent, "percent")
    app.add_template_filter(number, "number")
    app.jinja_env.globals["get_locale"] = get_locale
