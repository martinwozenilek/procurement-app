"""Locale selection, locale-aware Jinja filters, and parsing of numbers users type."""

import re
from decimal import Decimal

from babel.numbers import NumberFormatError, format_currency, format_decimal, format_percent, parse_decimal
from flask import current_app, g, request, session
from flask_babel import get_locale
from flask_login import current_user

# Shown in the language switch in their own language, so they are not translated.
LANGUAGE_NAMES = {"de": "Deutsch", "en": "English"}


def select_locale() -> str:
    """The user's saved language; when logged out, the one chosen on the login page;
    otherwise the browser's preference; otherwise the default."""
    languages = current_app.config["LANGUAGES"]
    api_user = g.get("api_user")  # set by the API's token check
    if api_user is not None and api_user.language in languages:
        return api_user.language
    if current_user and current_user.is_authenticated and current_user.language in languages:
        return current_user.language
    if session.get("language") in languages:
        return session["language"]
    return request.accept_languages.best_match(languages) or current_app.config[
        "BABEL_DEFAULT_LOCALE"
    ]


def money(cents: int | None, signed: bool = False) -> str:
    """Format integer cents as currency, e.g. 1.234,56 € (de) / €1,234.56 (en)."""
    if cents is None:
        return "–"
    amount = Decimal(cents) / 100
    text = format_currency(amount, current_app.config["CURRENCY"], locale=str(get_locale()))
    if signed and cents > 0:
        text = "+" + text
    return text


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


# Digits, grouping/decimal separators and an optional leading minus. Rules out
# "NaN", "Infinity" and "1e5", which Babel would otherwise accept.
_NUMBER_RE = re.compile(r"^-?[0-9][0-9.,\s']*$")


def parse_decimal_input(text: str, places: int) -> Decimal:
    """Parse a number typed in the current locale ("1.234,56" in de, "1,234.56" in en).

    Accepts a trailing or leading € or % sign. Raises ValueError with a
    translatable message if the text is not a number or has too many decimals.
    """
    from flask_babel import gettext as _

    cleaned = text.replace("€", "").replace("%", "").replace("\xa0", " ").replace("\u202f", " ").strip()
    if not _NUMBER_RE.match(cleaned):
        raise ValueError(_("Not a valid number."))
    try:
        value = parse_decimal(cleaned.replace(" ", ""), locale=str(get_locale()), strict=True)
    except NumberFormatError:
        raise ValueError(_("Not a valid number.")) from None
    if not value.is_finite():
        raise ValueError(_("Not a valid number."))
    if value.as_tuple().exponent < -places:
        raise ValueError(_("At most %(places)d decimal places.", places=places))
    return value


def format_decimal_input(value: Decimal | int, places: int, keep_zeros: bool = True) -> str:
    """Format a number for an input field, in the current locale, without currency sign."""
    pattern = "#,##0." + ("0" if keep_zeros else "#") * places if places else "#,##0"
    return format_decimal(value, format=pattern, locale=str(get_locale()))


def date_filter(value) -> str:
    """A date in the user's locale ("26.12.2026" / "Dec 26, 2026"); "–" for None."""
    if value is None:
        return "–"
    from flask_babel import format_date

    return format_date(value, "medium")


def datetime_filter(value) -> str:
    """Date and time in the user's locale, e.g. "26.12.2026, 22:30". The value is shown as is
    (no time zone conversion), so pass local time."""
    if value is None:
        return "–"
    return f"{date_filter(value)}, {value:%H:%M}"


def init_app(app) -> None:
    app.add_template_filter(money, "money")
    app.add_template_filter(percent, "percent")
    app.add_template_filter(number, "number")
    app.add_template_filter(date_filter, "date")
    app.add_template_filter(datetime_filter, "datetime")
    app.jinja_env.globals["get_locale"] = get_locale
