"""Milestone 2: login, logout, route protection and the user CLI."""

import pytest
from sqlalchemy import select

from app.models import User


def _login(client, username="anna", password="secret", next_=None):
    url = "/login" + (f"?next={next_}" if next_ else "")
    return client.post(url, data={"username": username, "password": password})


def test_routes_require_login(client):
    resp = client.get("/")
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("/login?next=/")


def test_unknown_route_still_404s_when_logged_out(client):
    # 404 rather than a login redirect is fine: there is nothing behind it.
    assert client.get("/does-not-exist").status_code == 404


def test_login_page_and_static_are_public(client):
    assert client.get("/login").status_code == 200
    assert client.get("/static/app.css").status_code == 200


def test_login_success(client, user):
    resp = _login(client)
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"
    page = client.get("/").get_data(as_text=True)
    assert "Anna Admin" in page


@pytest.mark.parametrize(("username", "password"), [("anna", "wrong"), ("nobody", "secret")])
def test_login_failure(client, user, username, password):
    resp = _login(client, username, password)
    assert resp.status_code == 200
    assert "Benutzername oder Passwort" in resp.get_data(as_text=True)
    assert client.get("/").status_code == 302


def test_login_redirects_to_next(client, user):
    resp = _login(client, next_="/static/app.css")
    assert resp.headers["Location"] == "/static/app.css"


@pytest.mark.parametrize("target", ["https://evil.example/", "//evil.example/", "javascript:alert(1)"])
def test_login_ignores_external_next(client, user, target):
    resp = _login(client, next_=target)
    assert resp.headers["Location"] == "/"


def test_login_page_redirects_when_logged_in(auth_client):
    resp = auth_client.get("/login")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"


def test_logout(auth_client):
    resp = auth_client.post("/logout")
    assert resp.status_code == 302
    assert auth_client.get("/").status_code == 302


def test_logout_requires_post(auth_client):
    assert auth_client.get("/logout").status_code == 405


# --- CLI ---------------------------------------------------------------------


def _user(db, username):
    return db.session.scalar(select(User).where(User.username == username))


def test_cli_create_user(app, db):
    runner = app.test_cli_runner()
    result = runner.invoke(
        args=["user", "create", "bob", "--display-name", "Bob B", "--language", "en", "--password", "pw1"]
    )
    assert result.exit_code == 0, result.output
    bob = _user(db, "bob")
    assert bob.display_name == "Bob B"
    assert bob.language == "en"
    assert bob.check_password("pw1")


def test_cli_create_user_prompts_for_password(app, db):
    result = app.test_cli_runner().invoke(args=["user", "create", "carl"], input="pw2\npw2\n")
    assert result.exit_code == 0, result.output
    carl = _user(db, "carl")
    assert carl.check_password("pw2")
    assert carl.language == "de"
    assert carl.display_name == "carl"


def test_cli_create_duplicate_user_fails(app, user):
    result = app.test_cli_runner().invoke(args=["user", "create", "anna", "--password", "x"])
    assert result.exit_code != 0
    assert "already exists" in result.output


def test_cli_list_users(app, user):
    result = app.test_cli_runner().invoke(args=["user", "list"])
    assert "anna\tAnna Admin\tde" in result.output


def test_cli_set_password(app, db, user):
    result = app.test_cli_runner().invoke(args=["user", "set-password", "anna", "--password", "new"])
    assert result.exit_code == 0, result.output
    db.session.refresh(user)
    assert user.check_password("new")


def test_cli_set_password_unknown_user(app, db):
    result = app.test_cli_runner().invoke(args=["user", "set-password", "ghost", "--password", "x"])
    assert result.exit_code != 0
    assert "not found" in result.output
