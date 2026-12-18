"""Рольова модель доступу (RBAC) Expense Service: user / auditor / admin.

Дані для кожного тесту:

    id  користувач   роль      персональна категорія   запис
    1   admin        admin
    2   auditor      auditor
    3   anna         user      2 "Anna's"              1 (категорія 1)
    4   petro        user      3 "Petro's"             2 (категорія 3)

Категорія 1 "Food" глобальна. В Анни й Петра на рахунку по 1000.
Користувачів (id і ролі) видає User Service, тут - FakeUserService.
Доступи до /users і /user/<id> перевіряють тести user_service/.
"""

import pytest

ADMIN, AUDITOR, ANNA, PETRO = 1, 2, 3, 4
GLOBAL_CATEGORY, ANNA_CATEGORY, PETRO_CATEGORY = 1, 2, 3
ANNA_RECORD, PETRO_RECORD = 1, 2
FORBIDDEN = {"error": "forbidden", "message": "Access denied: insufficient privileges"}


@pytest.fixture
def actors(make_user):
    actors = {
        "admin": make_user("admin", "admin"),
        "auditor": make_user("auditor", "auditor"),
        "anna": make_user("anna"),
        "petro": make_user("petro"),
    }
    admin, anna, petro = actors["admin"], actors["anna"], actors["petro"]
    admin.post("/category/global", json={"name": "Food"})
    anna.post("/category", json={"name": "Anna's"})
    petro.post("/category", json={"name": "Petro's"})
    for client in (anna, petro):
        client.post(f"/user/{client.user_id}/account/deposit", json={"amount": 1000})
    anna.post("/record", json={"category_id": GLOBAL_CATEGORY, "amount": 10})
    petro.post("/record", json={"category_id": PETRO_CATEGORY, "amount": 20})
    return actors


def access_matrix():
    """(хто, метод, шлях, тіло, очікуваний статус) для кожної клітинки матриці."""
    deposit = {"amount": 5}
    new_category = {"name": "New"}
    yield from [
        # Рахунок: user - свій, auditor - лише перегляд, admin - будь-який
        ("anna", "GET", f"/user/{ANNA}/account", None, 200),
        ("anna", "GET", f"/user/{PETRO}/account", None, 404),
        ("anna", "GET", f"/user/{ADMIN}/account", None, 404),
        ("auditor", "GET", f"/user/{ANNA}/account", None, 200),
        ("auditor", "GET", "/user/99/account", None, 404),
        ("auditor", "GET", f"/user/{PETRO}/account", None, 200),
        ("admin", "GET", f"/user/{PETRO}/account", None, 200),
        ("anna", "POST", f"/user/{ANNA}/account/deposit", deposit, 200),
        ("anna", "POST", f"/user/{PETRO}/account/deposit", deposit, 404),
        ("auditor", "POST", f"/user/{ANNA}/account/deposit", deposit, 403),
        ("admin", "POST", f"/user/{ANNA}/account/deposit", deposit, 200),
        # Створення витрати: user - собі, auditor - 403, admin - будь-кому
        ("anna", "POST", "/record", {"category_id": 1, "amount": 1}, 201),
        (
            "anna",
            "POST",
            "/record",
            {"user_id": ANNA, "category_id": 1, "amount": 1},
            201,
        ),
        (
            "anna",
            "POST",
            "/record",
            {"user_id": PETRO, "category_id": 1, "amount": 1},
            400,
        ),
        (
            "auditor",
            "POST",
            "/record",
            {"user_id": ANNA, "category_id": 1, "amount": 1},
            403,
        ),
        (
            "admin",
            "POST",
            "/record",
            {"user_id": ANNA, "category_id": 1, "amount": 1},
            201,
        ),
        # Перегляд і видалення витрати: user - свої, auditor - перегляд, admin - усі
        ("anna", "GET", f"/record/{ANNA_RECORD}", None, 200),
        ("anna", "GET", f"/record/{PETRO_RECORD}", None, 404),
        ("auditor", "GET", f"/record/{PETRO_RECORD}", None, 200),
        ("admin", "GET", f"/record/{PETRO_RECORD}", None, 200),
        ("anna", "DELETE", f"/record/{ANNA_RECORD}", None, 204),
        ("anna", "DELETE", f"/record/{PETRO_RECORD}", None, 404),
        ("auditor", "DELETE", f"/record/{ANNA_RECORD}", None, 403),
        ("admin", "DELETE", f"/record/{PETRO_RECORD}", None, 204),
        # Фільтрація: user - лише за своїм user_id, auditor і admin - за всіма
        ("anna", "GET", f"/record?user_id={ANNA}", None, 200),
        ("anna", "GET", f"/record?user_id={PETRO}", None, 404),
        ("anna", "GET", "/record", None, 200),
        ("auditor", "GET", f"/record?user_id={PETRO}", None, 200),
        ("admin", "GET", f"/record?user_id={PETRO}&category_id=3", None, 200),
        # Глобальні категорії: створює й видаляє лише admin
        ("anna", "POST", "/category/global", new_category, 403),
        ("auditor", "POST", "/category/global", new_category, 403),
        ("admin", "POST", "/category/global", new_category, 201),
        ("anna", "DELETE", f"/category/{GLOBAL_CATEGORY}", None, 403),
        ("auditor", "DELETE", f"/category/{GLOBAL_CATEGORY}", None, 403),
        ("admin", "DELETE", f"/category/{GLOBAL_CATEGORY}", None, 204),
        # Персональні категорії: user - свої, auditor - перегляд, admin - усі
        ("anna", "GET", "/category", None, 200),
        ("auditor", "GET", "/category", None, 200),
        ("anna", "POST", "/category", new_category, 201),
        ("auditor", "POST", "/category", new_category, 403),
        ("admin", "POST", "/category", new_category, 201),
        ("anna", "DELETE", f"/category/{ANNA_CATEGORY}", None, 204),
        ("anna", "DELETE", f"/category/{PETRO_CATEGORY}", None, 404),
        ("auditor", "DELETE", f"/category/{ANNA_CATEGORY}", None, 403),
        ("admin", "DELETE", f"/category/{PETRO_CATEGORY}", None, 204),
    ]


@pytest.mark.parametrize(
    ("actor", "method", "path", "body", "status"),
    list(access_matrix()),
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_access_matrix(actors, actor, method, path, body, status):
    response = actors[actor].open(path, method=method, json=body)

    assert response.status_code == status, response.get_json()
    if status == 403:
        assert response.get_json() == FORBIDDEN


# --- Звичайний користувач бачить лише своє -----------------------------------


def category_ids(client):
    return [category["id"] for category in client.get("/category").get_json()]


def record_ids(client, query=""):
    return [record["id"] for record in client.get(f"/record{query}").get_json()]


def test_user_sees_global_and_own_categories(actors):
    assert category_ids(actors["anna"]) == [GLOBAL_CATEGORY, ANNA_CATEGORY]
    assert category_ids(actors["petro"]) == [GLOBAL_CATEGORY, PETRO_CATEGORY]
    assert actors["anna"].get("/category").get_json()[1] == {
        "id": ANNA_CATEGORY,
        "name": "Anna's",
        "owner_id": ANNA,
    }


@pytest.mark.parametrize("actor", ["auditor", "admin"])
def test_auditor_and_admin_see_all_categories(actors, actor):
    assert category_ids(actors[actor]) == [1, 2, 3]


def test_user_filters_only_own_records(actors):
    anna = actors["anna"]

    assert record_ids(anna) == [ANNA_RECORD]
    assert record_ids(anna, f"?user_id={ANNA}") == [ANNA_RECORD]
    # Фільтр лише за категорією теж не показує чужих записів
    assert record_ids(anna, f"?category_id={PETRO_CATEGORY}") == []
    assert record_ids(actors["petro"], f"?category_id={PETRO_CATEGORY}") == [
        PETRO_RECORD
    ]


@pytest.mark.parametrize("actor", ["auditor", "admin"])
def test_auditor_and_admin_filter_any_user(actors, actor):
    assert record_ids(actors[actor], f"?user_id={PETRO}") == [PETRO_RECORD]
    assert record_ids(actors[actor], f"?category_id={GLOBAL_CATEGORY}") == [ANNA_RECORD]


@pytest.mark.parametrize("actor", ["auditor", "admin"])
def test_auditor_and_admin_must_pass_a_filter(actors, actor):
    response = actors[actor].get("/record")

    assert response.status_code == 400
    assert "_schema" in response.get_json()["errors"]


def test_foreign_data_looks_like_missing_data(actors):
    """Чужий об'єкт і неіснуючий дають однакову відповідь: id не розкриваються."""
    anna = actors["anna"]

    for foreign_path, missing_path in [
        (f"/user/{PETRO}/account", "/user/99/account"),
        (f"/record/{PETRO_RECORD}", "/record/99"),
    ]:
        foreign, missing = anna.get(foreign_path), anna.get(missing_path)
        assert foreign.status_code == missing.status_code == 404
        assert foreign.get_json()["error"] == missing.get_json()["error"]


def test_user_cannot_use_foreign_personal_category(actors):
    response = actors["anna"].post(
        "/record", json={"category_id": PETRO_CATEGORY, "amount": 1}
    )

    assert response.status_code == 400
    assert response.get_json()["message"] == (
        f"Category with id {PETRO_CATEGORY} does not exist"
    )


def test_user_can_use_own_personal_category(actors):
    response = actors["anna"].post(
        "/record", json={"category_id": ANNA_CATEGORY, "amount": 1}
    )

    assert response.status_code == 201
    assert response.get_json()["user_id"] == ANNA


def test_admin_cannot_put_record_into_category_of_another_user(actors):
    """Категорія запису - глобальна або персональна категорія власника запису."""
    body = {"user_id": ANNA, "category_id": PETRO_CATEGORY, "amount": 1}

    assert actors["admin"].post("/record", json=body).status_code == 400


# --- Аудитор лише читає ------------------------------------------------------


AUDITOR_WRITES = [
    ("POST", "/record", {"user_id": ANNA, "category_id": 1, "amount": 1}),
    ("DELETE", f"/record/{ANNA_RECORD}", None),
    ("POST", "/category", {"name": "X"}),
    ("POST", "/category/global", {"name": "X"}),
    ("DELETE", f"/category/{ANNA_CATEGORY}", None),
    ("POST", f"/user/{ANNA}/account/deposit", {"amount": 1}),
]


def snapshot(admin):
    return {
        "categories": admin.get("/category").get_json(),
        "records": admin.get(f"/record?user_id={ANNA}").get_json(),
        "account": admin.get(f"/user/{ANNA}/account").get_json(),
    }


def test_auditor_writes_change_nothing(actors):
    before = snapshot(actors["admin"])

    for method, path, body in AUDITOR_WRITES:
        response = actors["auditor"].open(path, method=method, json=body)
        assert response.status_code == 403, (method, path)

    assert snapshot(actors["admin"]) == before


def test_auditor_reads_everything(actors):
    auditor = actors["auditor"]

    assert len(auditor.get(f"/record?category_id={GLOBAL_CATEGORY}").get_json()) == 1
    assert auditor.get(f"/user/{PETRO}/account").get_json()["balance"] == "980.00"


# --- Адміністратор -----------------------------------------------------------


def test_admin_deletes_any_record(actors):
    admin = actors["admin"]

    assert admin.delete(f"/record/{ANNA_RECORD}").status_code == 204
    assert admin.delete(f"/record/{PETRO_RECORD}").status_code == 204
    assert admin.get(f"/record/{ANNA_RECORD}").status_code == 404
