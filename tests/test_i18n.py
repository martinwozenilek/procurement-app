"""Milestone 6: language switch, catalog completeness, error pages."""

import os
import re
from pathlib import Path

import pytest
from babel.messages.frontend import CommandLineInterface
from babel.messages.pofile import read_po

ROOT = Path(__file__).resolve().parent.parent
PO = ROOT / "app/translations/de/LC_MESSAGES/messages.po"


def _html_lang(page):
    start = page.index('<html lang="') + len('<html lang="')
    return page[start:page.index('"', start)]


# --- catalog -------------------------------------------------------------------------


def test_catalog_is_fully_translated():
    with PO.open("rb") as f:
        catalog = read_po(f)
    missing = [m.id for m in catalog if m.id and (not m.string or "fuzzy" in m.flags)]
    assert missing == [], f"untranslated or fuzzy: {missing}"


def test_catalog_contains_every_marked_string(tmp_path):
    """Fails when a new _() string was added but `pybabel extract/update` was not run."""
    pot = tmp_path / "messages.pot"
    cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        CommandLineInterface().run(
            ["pybabel", "-q", "extract", "-F", "babel.cfg", "-k", "_l", "-o", str(pot), "--no-location", "."]
        )
    finally:
        os.chdir(cwd)
    with pot.open("rb") as f:
        extracted = {m.id for m in read_po(f) if m.id}
    with PO.open("rb") as f:
        translated = {m.id for m in read_po(f) if m.id}
    assert extracted - translated == set(), "run pybabel extract + update, then translate"


# --- language switch -----------------------------------------------------------------


def test_switch_on_login_page(client):
    page = client.get("/login", headers={"Accept-Language": "de"}).get_data(as_text=True)
    assert _html_lang(page) == "de"
    resp = client.post("/settings/language", data={"language": "en", "next": "/login"})
    assert resp.status_code == 302 and resp.headers["Location"] == "/login"
    page = client.get("/login", headers={"Accept-Language": "de"}).get_data(as_text=True)
    assert _html_lang(page) == "en"
    assert "Log in" in page


def test_switch_saves_user_language(auth_client, db, user):
    resp = auth_client.post("/settings/language", data={"language": "en", "next": "/"})
    assert resp.headers["Location"] == "/"
    db.session.refresh(user)
    assert user.language == "en"
    page = auth_client.get("/").get_data(as_text=True)
    assert _html_lang(page) == "en"
    assert "Procurements" in page


def test_user_language_wins_over_session(client, db, user):
    # Chosen English while logged out, but the user's saved language is German.
    client.post("/settings/language", data={"language": "en"})
    client.post("/login", data={"username": "anna", "password": "secret"})
    from flask_babel import refresh

    refresh()
    assert _html_lang(client.get("/").get_data(as_text=True)) == "de"


def test_current_language_is_marked(auth_client):
    page = auth_client.get("/").get_data(as_text=True)
    buttons = dict(re.findall(r'<button[^>]*value="(de|en)"[^>]*?(aria-current="true")?>', page, re.S))
    assert buttons == {"de": 'aria-current="true"', "en": ""}


@pytest.mark.parametrize("value", ["fr", "", None])
def test_invalid_language(client, value):
    data = {} if value is None else {"language": value}
    assert client.post("/settings/language", data=data).status_code == 400


def test_language_ignores_external_next(client):
    resp = client.post("/settings/language", data={"language": "en", "next": "//evil.example"})
    assert resp.headers["Location"] == "/"


# --- error pages -------------------------------------------------------------------------


def test_404_page_translated(auth_client):
    resp = auth_client.get("/procurements/999/edit")
    assert resp.status_code == 404
    page = resp.get_data(as_text=True)
    assert "Seite nicht gefunden" in page and "Zurück zu den Vergaben" in page


def test_405_page(auth_client):
    resp = auth_client.get("/logout")
    assert resp.status_code == 405
    assert "Methode nicht erlaubt" in resp.get_data(as_text=True)


def test_csrf_error_page(app, user):
    app.config["WTF_CSRF_ENABLED"] = True
    client = app.test_client()
    resp = client.post("/login", data={"username": "anna", "password": "secret"},
                       headers={"Accept-Language": "de"})
    assert resp.status_code == 400
    assert "Das Formular ist abgelaufen" in resp.get_data(as_text=True)


def test_500_page(app, user):
    # Routes must be registered before the app serves its first request.
    @app.get("/boom")
    def boom():
        raise RuntimeError("boom")

    app.config["PROPAGATE_EXCEPTIONS"] = False
    client = app.test_client()
    client.post("/login", data={"username": "anna", "password": "secret"})
    resp = client.get("/boom")
    assert resp.status_code == 500
    assert "Etwas ist schiefgelaufen" in resp.get_data(as_text=True)
