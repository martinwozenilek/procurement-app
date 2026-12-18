"""Per-user display settings (theme; the language switch follows in milestone 6)."""

from flask import Blueprint, abort, redirect, request
from flask_babel import lazy_gettext as _l
from flask_login import current_user

from ..auth import safe_next
from ..extensions import db
from ..models import User

bp = Blueprint("settings", __name__, url_prefix="/settings")

THEME_LABELS = {"auto": _l("System"), "light": _l("Light"), "dark": _l("Dark")}


def _next_theme(theme: str) -> str:
    themes = User.THEMES
    return themes[(themes.index(theme) + 1) % len(themes)]


@bp.app_context_processor
def inject_theme():
    theme = current_user.theme if current_user.is_authenticated else "auto"
    return {
        "theme": theme,
        "theme_label": THEME_LABELS[theme],
        "next_theme": _next_theme(theme),
        "next_theme_label": THEME_LABELS[_next_theme(theme)],
    }


@bp.post("/theme")
def theme():
    value = request.form.get("theme")
    if value not in User.THEMES:
        abort(400)
    current_user.theme = value
    db.session.commit()
    return redirect(safe_next(request.form.get("next")))
