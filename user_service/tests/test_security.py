"""Модульні тести app/security.py: паролі, декоратор ролей, налаштування."""

import pytest
from argon2 import extract_parameters
from argon2.profiles import RFC_9106_LOW_MEMORY
from flask_jwt_extended import create_access_token

from app import create_app
from app.config import make_config
from app.security import (
    MIN_SECRET_LENGTH,
    hash_password,
    jwt,
    needs_rehash,
    roles_required,
    verify_password,
)
from tests.conftest import make_test_config

# --- Паролі ------------------------------------------------------------------


@pytest.fixture
def context(app):
    with app.app_context():
        yield


@pytest.mark.usefixtures("context")
def test_hash_is_argon2id():
    hashed = hash_password("secret password")

    assert hashed.startswith("$argon2id$v=19$")
    assert "secret password" not in hashed


@pytest.mark.usefixtures("context")
def test_hash_uses_random_salt():
    assert hash_password("secret password") != hash_password("secret password")


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        ("secret password", True),
        ("secret passwor", False),
        ("Secret password", False),
        ("secret password ", False),
        ("", False),
    ],
)
def test_verify_password(candidate, expected):
    assert verify_password(candidate, hash_password("secret password")) is expected


@pytest.mark.usefixtures("context")
def test_unicode_password():
    assert verify_password("пароль🔐", hash_password("пароль🔐"))


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(
    "hashed",
    [
        "!",
        "",
        "secret password",
        "5ebe2294ecd0e0f08eab7690d2a6ee69",  # MD5 від "secret"
        "$2b$12$abcdefghijklmnopqrstuuJ5lV8hS1ZqYFzV7F5hQqv0L4l7ZB4K6",  # bcrypt
    ],
)
def test_foreign_or_broken_hash_never_verifies(hashed):
    assert verify_password("secret password", hashed) is False
    assert verify_password(hashed, hashed) is False


def test_production_parameters_follow_rfc_9106(app):
    """Без перевизначень застосунок хешує з профілем RFC 9106 (64 МіБ, t=3, p=4)."""
    production = create_app(make_config())

    with production.app_context():
        parameters = extract_parameters(hash_password("secret password"))

    assert parameters == RFC_9106_LOW_MEMORY


@pytest.mark.usefixtures("context")
def test_needs_rehash_detects_weaker_parameters(app):
    weak = hash_password("secret password")
    production = create_app(make_config())

    with production.app_context():
        assert needs_rehash(weak)
        assert not needs_rehash(hash_password("secret password"))


# --- Декоратор ролей ---------------------------------------------------------


@pytest.fixture
def guarded_app(monkeypatch):
    """Окремий застосунок з маршрутом, доступним лише auditor та admin.

    Перевіряється лише декоратор, без БД, тому пошук власника токена вимкнено.
    """
    monkeypatch.setattr(jwt, "_user_lookup_callback", None)
    app = create_app(make_test_config())

    @app.get("/guarded")
    @roles_required("auditor", "admin")
    def guarded():
        return {"ok": True}

    return app


def call_guarded(app, roles):
    with app.app_context():
        token = create_access_token(identity="1", additional_claims={"roles": roles})
    return app.test_client().get(
        "/guarded", headers={"Authorization": f"Bearer {token}"}
    )


@pytest.mark.parametrize(
    ("roles", "status"),
    [
        (["admin"], 200),
        (["auditor"], 200),
        (["user", "auditor"], 200),
        (["user"], 403),
        ([], 403),
        (["Admin"], 403),
    ],
)
def test_roles_required(guarded_app, roles, status):
    assert call_guarded(guarded_app, roles).status_code == status


def test_roles_required_without_token(guarded_app):
    response = guarded_app.test_client().get("/guarded")

    assert response.status_code == 401


def test_roles_required_keeps_function_name(guarded_app):
    assert guarded_app.view_functions["guarded"].__name__ == "guarded"


# --- Налаштування ------------------------------------------------------------


@pytest.mark.parametrize("secret", [None, "", "x" * (MIN_SECRET_LENGTH - 1)])
def test_app_refuses_to_start_without_strong_secret(secret):
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        create_app(make_test_config() | {"JWT_SECRET_KEY": secret})


def test_token_lifetime_comes_from_environment(monkeypatch):
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRES_MINUTES", "15")

    assert make_config()["JWT_ACCESS_TOKEN_EXPIRES"].total_seconds() == 900
