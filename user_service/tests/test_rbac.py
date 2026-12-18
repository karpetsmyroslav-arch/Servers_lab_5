"""Рольова модель доступу (RBAC) до REST API User Service.

    id  користувач   роль
    1   admin        admin
    2   auditor      auditor
    3   anna         user
    4   petro        user

Доступи до рахунків, категорій і витрат перевіряють тести Expense Service.
"""

import pytest

from app.models import Role

ADMIN, AUDITOR, ANNA, PETRO = 1, 2, 3, 4
FORBIDDEN = {"error": "forbidden", "message": "Access denied: insufficient privileges"}


@pytest.fixture
def actors(make_user):
    return {
        "admin": make_user("admin", Role.ADMIN),
        "auditor": make_user("auditor", Role.AUDITOR),
        "anna": make_user("anna"),
        "petro": make_user("petro"),
    }


ACCESS_MATRIX = [
    # Список користувачів: user - 403, auditor і admin - читання
    ("anna", "GET", "/users", None, 403),
    ("auditor", "GET", "/users", None, 200),
    ("admin", "GET", "/users", None, 200),
    # Профіль: user - лише свій (чужий 404), auditor і admin - будь-який
    ("anna", "GET", f"/user/{ANNA}", None, 200),
    ("anna", "GET", f"/user/{PETRO}", None, 404),
    ("anna", "GET", f"/user/{ADMIN}", None, 404),
    ("auditor", "GET", f"/user/{ANNA}", None, 200),
    ("admin", "GET", f"/user/{ANNA}", None, 200),
    # Видалення користувачів і зміна ролей - лише admin
    ("anna", "DELETE", f"/user/{PETRO}", None, 403),
    ("anna", "DELETE", f"/user/{ANNA}", None, 403),
    ("auditor", "DELETE", f"/user/{PETRO}", None, 403),
    ("admin", "DELETE", f"/user/{PETRO}", None, 204),
    ("anna", "PATCH", f"/user/{ANNA}/role", {"role": "admin"}, 403),
    ("auditor", "PATCH", f"/user/{AUDITOR}/role", {"role": "admin"}, 403),
    ("admin", "PATCH", f"/user/{PETRO}/role", {"role": "auditor"}, 200),
]


@pytest.mark.parametrize(
    ("actor", "method", "path", "body", "status"),
    ACCESS_MATRIX,
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_access_matrix(actors, actor, method, path, body, status):
    response = actors[actor].open(path, method=method, json=body)

    assert response.status_code == status, response.get_json()
    if status == 403:
        assert response.get_json() == FORBIDDEN


def test_foreign_profile_looks_like_missing_profile(actors):
    """Чужий профіль і неіснуючий дають однакову відповідь: id не розкриваються."""
    anna = actors["anna"]

    foreign, missing = anna.get(f"/user/{PETRO}"), anna.get("/user/99")

    assert foreign.status_code == missing.status_code == 404
    assert foreign.get_json()["error"] == missing.get_json()["error"]


def test_auditor_writes_change_nothing(actors):
    before = actors["admin"].get("/users").get_json()

    for method, path, body in [
        ("DELETE", f"/user/{ANNA}", None),
        ("PATCH", f"/user/{ANNA}/role", {"role": "admin"}),
    ]:
        response = actors["auditor"].open(path, method=method, json=body)
        assert response.status_code == 403, (method, path)

    assert actors["admin"].get("/users").get_json() == before


def test_auditor_reads_everything(actors):
    users = actors["auditor"].get("/users").get_json()

    assert [user["username"] for user in users] == [
        "admin",
        "auditor",
        "anna",
        "petro",
    ]


def test_admin_changes_role(actors):
    response = actors["admin"].patch(f"/user/{PETRO}/role", json={"role": "auditor"})

    assert response.status_code == 200
    assert response.get_json() == {
        "id": PETRO,
        "username": "petro",
        "name": "Petro",
        "role": "auditor",
    }


@pytest.mark.parametrize(
    "body", [{}, {"role": "superuser"}, {"role": "Admin"}, {"role": None}]
)
def test_admin_changes_role_with_invalid_body(actors, body):
    response = actors["admin"].patch(f"/user/{PETRO}/role", json=body)

    assert response.status_code == 400
    assert list(response.get_json()["errors"]) == ["role"]


def test_admin_changes_role_of_missing_user(actors):
    response = actors["admin"].patch("/user/99/role", json={"role": "admin"})

    assert response.status_code == 404
