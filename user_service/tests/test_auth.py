"""End-to-end тести реєстрації, входу та JWT-аутентифікації."""

from datetime import datetime, timedelta, timezone

import jwt as pyjwt
import pytest
from flask_jwt_extended import create_access_token, decode_token
from sqlalchemy import select, update

from app.models import Role, User, db
from tests.conftest import PASSWORD, authorized_client

# --- Приклади з технічного завдання -------------------------------------------


def test_liveness_timestamp(client):
    response = client.get("/healthz/live")
    assert response.status_code == 200
    assert response.json["status"] == "alive"


@pytest.mark.freeze_time("2026-10-05 12:00:00")
def test_frozen_time_check(client):
    response = client.get("/healthz/live")
    assert response.json["timestamp"].startswith("2026-10-05T12:00:00")


def test_rbac_forbidden_access(client, user_jwt_header):
    # Звичайний user намагається викликати маршрут аудитора й адміна
    response = client.get("/users", headers=user_jwt_header)
    assert response.status_code == 403
    assert response.json["error"] == "forbidden"


# --- Реєстрація --------------------------------------------------------------


def register(client, username="anna", password=PASSWORD, **extra):
    return client.post(
        "/register", json={"username": username, "password": password, **extra}
    )


def login(client, username="anna", password=PASSWORD):
    return client.post("/login", json={"username": username, "password": password})


def test_register(client):
    response = register(client, "  Anna.K ", name="Анна")

    assert response.status_code == 201
    assert response.headers["Location"] == "/user/1"
    # Роль за замовчуванням - user; пароль і хеш у відповідь не потрапляють
    assert response.get_json() == {
        "id": 1,
        "username": "anna.k",
        "name": "Анна",
        "role": "user",
    }


def test_name_defaults_to_username(client):
    assert register(client).get_json()["name"] == "anna"


def test_password_is_stored_as_argon2id_hash(app, client):
    register(client)

    with app.app_context():
        stored = db.session.scalar(select(User.password_hash))
    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored


def test_same_password_gives_different_hashes(app, client):
    register(client, "anna")
    register(client, "petro")

    with app.app_context():
        first, second = db.session.scalars(select(User.password_hash))
    assert first != second  # у кожного хешу своя випадкова сіль


@pytest.mark.parametrize("username", ["anna", "ANNA", " Anna "])
def test_username_must_be_unique(client, username):
    register(client, "anna")

    response = register(client, username)

    assert response.status_code == 409
    assert response.get_json() == {
        "error": "conflict",
        "message": "Username 'anna' is already taken",
    }


@pytest.mark.parametrize("role", ["admin", "auditor", "user"])
def test_role_cannot_be_chosen_at_registration(client, role):
    response = register(client, role=role)

    assert response.status_code == 400
    assert list(response.get_json()["errors"]) == ["role"]
    assert login(client).status_code == 401


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"password": PASSWORD}, "username"),
        ({"username": "anna"}, "password"),
        ({"username": "an", "password": PASSWORD}, "username"),
        ({"username": "x" * 51, "password": PASSWORD}, "username"),
        ({"username": "anna k", "password": PASSWORD}, "username"),
        ({"username": "анна", "password": PASSWORD}, "username"),
        ({"username": "anna", "password": "short"}, "password"),
        ({"username": "anna", "password": "x" * 129}, "password"),
        ({"username": "anna", "password": 12345678}, "password"),
        ({"username": "anna", "password": PASSWORD, "name": ""}, "name"),
    ],
)
def test_register_with_invalid_body(client, body, field):
    response = client.post("/register", json=body)

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"
    assert list(response.get_json()["errors"]) == [field]


# --- Вхід --------------------------------------------------------------------


def test_login_returns_access_token(app, client):
    register(client)

    response = login(client, username="ANNA")

    assert response.status_code == 200
    body = response.get_json()
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == 3600
    with app.app_context():
        claims = decode_token(body["access_token"])
    assert claims["sub"] == "1"
    assert claims["roles"] == ["user"]
    assert claims["type"] == "access"
    assert claims["exp"] - claims["iat"] == 3600


def test_token_header_uses_hs256(client):
    register(client)
    token = login(client).get_json()["access_token"]

    assert pyjwt.get_unverified_header(token)["alg"] == "HS256"


def test_login_and_use_token(client):
    """Повний сценарій: реєстрація, вхід, запит із заголовком Authorization."""
    register(client)
    token = login(client).get_json()["access_token"]

    response = client.get("/user/1", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.get_json()["username"] == "anna"


@pytest.mark.parametrize(
    ("username", "password"),
    [("anna", "wrong password"), ("anna", PASSWORD.upper()), ("nobody", PASSWORD)],
)
def test_login_with_wrong_credentials(client, username, password):
    register(client)

    response = login(client, username, password)

    # Однакова відповідь для неіснуючого логіна та хибного пароля
    assert response.status_code == 401
    assert response.get_json() == {
        "error": "invalid_credentials",
        "message": "Invalid username or password",
    }


@pytest.mark.parametrize(
    "body", [{}, {"username": "anna"}, {"password": PASSWORD}, {"username": 1}]
)
def test_login_with_invalid_body(client, body):
    response = client.post("/login", json=body)

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"


def test_login_rehashes_password_with_stronger_parameters(app, client):
    register(client)
    with app.app_context():
        old_hash = db.session.scalar(select(User.password_hash))
    assert "t=1," in old_hash

    hasher = app.extensions["password_hasher"]
    app.config["ARGON2_TIME_COST"] = 2
    app.extensions["password_hasher"] = type(hasher)(
        time_cost=2, memory_cost=hasher.memory_cost, parallelism=hasher.parallelism
    )
    try:
        assert login(client).status_code == 200
    finally:
        app.config["ARGON2_TIME_COST"] = 1
        app.extensions["password_hasher"] = hasher

    with app.app_context():
        new_hash = db.session.scalar(select(User.password_hash))
    assert "t=2," in new_hash
    assert login(client).status_code == 200


def test_role_from_login_reflects_database(app, client):
    register(client)
    with app.app_context():
        db.session.execute(update(User).values(role=Role.AUDITOR))
        db.session.commit()

    token = login(client).get_json()["access_token"]

    with app.app_context():
        assert decode_token(token)["roles"] == ["auditor"]


# --- 401 Unauthorized --------------------------------------------------------


def assert_unauthorized(response, error="invalid_token"):
    assert response.status_code == 401
    assert response.get_json()["error"] == error
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


def test_request_without_token(client):
    response = client.get("/users")

    assert_unauthorized(response, "unauthorized")
    assert response.get_json()["message"] == "Missing Authorization Header"


@pytest.mark.parametrize(
    "header",
    ["Token abc", "Bearer", "Basic YW5uYTpwYXNz", "bearer"],
)
def test_malformed_authorization_header(client, header):
    response = client.get("/users", headers={"Authorization": header})

    assert response.status_code == 401
    assert response.get_json()["error"] in {"unauthorized", "invalid_token"}


def forge(payload, key, algorithm="HS256"):
    return pyjwt.encode(payload, key, algorithm=algorithm)


def valid_payload(user_id=1, roles=("user",)):
    now = datetime.now(timezone.utc)
    return {
        "sub": str(user_id),
        "type": "access",
        "fresh": False,
        "jti": "test",
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=5),
        "roles": list(roles),
    }


def test_garbage_token(client):
    response = client.get("/users", headers={"Authorization": "Bearer abc.def.ghi"})

    assert_unauthorized(response)


def test_token_signed_with_another_key(user):
    token = forge(valid_payload(user.user_id), "another-secret-key-0123456789abcdef")

    client = authorized_client(user.application, token)
    assert_unauthorized(client.get(f"/user/{user.user_id}"))


def test_token_with_tampered_roles(user):
    """Змінити роль у payload без ключа не можна: ламається підпис."""
    header, payload, signature = user.token.split(".")
    admin_payload = forge(valid_payload(user.user_id, ["admin"]), "x" * 32)
    tampered = ".".join([header, admin_payload.split(".")[1], signature])

    response = authorized_client(user.application, tampered).get("/users")

    assert_unauthorized(response)


def test_unsigned_token_is_rejected(user):
    """Токен з alg=none не приймається."""
    token = pyjwt.encode(valid_payload(user.user_id, ["admin"]), None, algorithm="none")

    assert_unauthorized(authorized_client(user.application, token).get("/users"))


def test_expired_token(app, user):
    with app.app_context():
        token = create_access_token(
            identity=str(user.user_id),
            additional_claims={"roles": ["user"]},
            expires_delta=timedelta(seconds=-1),
        )

    response = authorized_client(app, token).get(f"/user/{user.user_id}")

    assert_unauthorized(response)
    assert response.get_json()["message"] == "Access token has expired"


def test_token_expires_after_configured_time(client, freezer):
    register(client)
    token = login(client).get_json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    freezer.tick(timedelta(minutes=59))
    assert client.get("/user/1", headers=headers).status_code == 200
    freezer.tick(timedelta(minutes=2))
    assert_unauthorized(client.get("/user/1", headers=headers))


def test_token_of_deleted_user(admin, user):
    admin.delete(f"/user/{user.user_id}")

    assert_unauthorized(user.get(f"/user/{user.user_id}"))


def test_role_change_invalidates_old_token(client, admin, user):
    """Після зміни ролі старий токен не діє: нові права - лише після входу."""
    admin.patch(f"/user/{user.user_id}/role", json={"role": "admin"})

    assert_unauthorized(user.get("/users"))
    token = login(client).get_json()["access_token"]
    assert authorized_client(client.application, token).get("/users").status_code == 200


PUBLIC_ENDPOINTS = {"auth.register", "auth.login", "health.liveness_check"}
PUBLIC_ENDPOINTS |= {"health.readiness_check", "static"}


def protected_routes(app):
    for rule in app.url_map.iter_rules():
        if rule.endpoint in PUBLIC_ENDPOINTS:
            continue
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            # Підставляємо 1 замість кожного параметра шляху
            path = rule.rule
            for argument in rule.arguments:
                path = path.replace(f"<id:{argument}>", "1")
            yield method, path


def test_every_non_public_route_requires_token(app, client):
    """Усі маршрути, крім реєстрації, входу та healthz, вимагають токен."""
    routes = sorted(protected_routes(app))
    assert len(routes) == 4  # новий маршрут - додайте його сюди свідомо

    for method, path in routes:
        response = client.open(path, method=method, json={})
        assert response.status_code == 401, (method, path)


@pytest.mark.parametrize("path", ["/register", "/login"])
def test_auth_endpoints_are_public(client, path):
    # Без токена: 400 за порожнє тіло, а не 401
    assert client.post(path, json={}).status_code == 400


def test_placeholder_hash_cannot_log_in(app, client):
    """Хеш-заглушка "!" (обліковий запис без пароля) не відповідає жодному паролю."""
    with app.app_context():
        db.session.add(User(username="user1", name="Legacy", password_hash="!"))
        db.session.commit()

    assert login(client, "user1", "!").status_code == 401
    assert login(client, "user1", "").status_code == 401
