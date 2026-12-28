import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db as _db
from default_config import TestConfig


@pytest.fixture
def app():
    app = create_app(TestConfig)
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def db(app):
    return _db


@pytest.fixture
def user(db):
    from app.models import User

    u = User(username="anna", display_name="Anna Admin", language="de")
    # A cheap hash keeps the suite fast; check_password() reads the method from the hash.
    u.password_hash = generate_password_hash("secret", method="pbkdf2:sha256:1000")
    db.session.add(u)
    db.session.commit()
    return u


@pytest.fixture
def auth_client(client, user):
    """A test client already logged in as `user`."""
    resp = client.post("/login", data={"username": "anna", "password": "secret"})
    assert resp.status_code == 302
    return client
