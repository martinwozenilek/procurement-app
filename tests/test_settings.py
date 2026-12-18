"""Dark mode: the theme is stored per user and rendered by the server."""

import pytest


def _html_tag(page: str) -> str:
    return page[page.index("<html"):page.index(">", page.index("<html")) + 1]


def test_default_theme_follows_os(auth_client):
    page = auth_client.get("/").get_data(as_text=True)
    assert "data-theme" not in _html_tag(page)
    assert '<meta name="color-scheme" content="light dark">' in page


def test_login_page_follows_os(client):
    page = client.get("/login").get_data(as_text=True)
    assert "data-theme" not in _html_tag(page)
    assert "theme-toggle" not in page  # the toggle is only shown when logged in


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_set_theme(auth_client, db, user, theme):
    resp = auth_client.post("/settings/theme", data={"theme": theme, "next": "/procurements/new"})
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/procurements/new"
    db.session.refresh(user)
    assert user.theme == theme
    page = auth_client.get("/").get_data(as_text=True)
    assert f'data-theme="{theme}"' in _html_tag(page)
    assert f'<meta name="color-scheme" content="{theme}">' in page


def test_toggle_cycles_system_light_dark(auth_client, db, user):
    seen = []
    for _ in range(3):
        page = auth_client.get("/").get_data(as_text=True)
        start = page.index('name="theme" value="') + len('name="theme" value="')
        next_theme = page[start:page.index('"', start)]
        seen.append(next_theme)
        auth_client.post("/settings/theme", data={"theme": next_theme})
    assert seen == ["light", "dark", "auto"]
    db.session.refresh(user)
    assert user.theme == "auto"


def test_toggle_label_is_translated(auth_client):
    page = auth_client.get("/").get_data(as_text=True)
    assert 'title="Darstellung: System. Wechseln zu: Hell"' in page


@pytest.mark.parametrize("value", ["pink", "", None])
def test_invalid_theme(auth_client, db, user, value):
    data = {} if value is None else {"theme": value}
    assert auth_client.post("/settings/theme", data=data).status_code == 400
    db.session.refresh(user)
    assert user.theme == "auto"


def test_theme_ignores_external_next(auth_client):
    resp = auth_client.post("/settings/theme", data={"theme": "dark", "next": "https://evil.example/"})
    assert resp.headers["Location"] == "/"


def test_theme_requires_login(client):
    resp = client.post("/settings/theme", data={"theme": "dark"})
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("/login")
