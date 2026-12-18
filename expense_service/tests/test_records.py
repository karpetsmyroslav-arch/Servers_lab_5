from datetime import datetime, timedelta, timezone

import pytest

from app.schemas import FILTER_REQUIRED_MESSAGE


@pytest.fixture
def client(make_user):
    """Клієнт адміністратора (повний доступ, id 3).

    Двоє користувачів (id 1 і 2) з 1000 на рахунку і дві глобальні категорії,
    записів немає. Обмеження доступу перевіряє tests/test_rbac.py.
    """
    make_user("anna")
    make_user("petro")
    admin = make_user("admin", "admin")
    for user_id in (1, 2):
        admin.post(f"/user/{user_id}/account/deposit", json={"amount": 1000})
    for name in ("Food", "Transport"):
        admin.post("/category/global", json={"name": name})
    return admin


def add_record(client, user_id=1, category_id=1, amount=10):
    return client.post(
        "/record",
        json={"user_id": user_id, "category_id": category_id, "amount": amount},
    )


def balance(client, user_id=1):
    return client.get(f"/user/{user_id}/account").get_json()["balance"]


def test_create_and_get_record(client):
    created = add_record(client, user_id=1, category_id=2, amount=149.9)

    assert created.status_code == 201
    assert created.headers["Location"] == "/record/1"
    body = created.get_json()
    assert body.pop("remaining_balance") == "850.10"
    assert client.get("/record/1").get_json() == body

    created_at = datetime.fromisoformat(body.pop("created_at"))
    assert created_at.utcoffset() == timedelta(0)
    assert abs(datetime.now(timezone.utc) - created_at) < timedelta(seconds=5)
    assert body == {"id": 1, "user_id": 1, "category_id": 2, "amount": "149.90"}


def test_record_amount_is_debited_from_account(client):
    add_record(client, user_id=1, amount="0.01")
    add_record(client, user_id=1, amount="99.99")

    assert balance(client, 1) == "900.00"
    assert balance(client, 2) == "1000.00"


def test_whole_balance_can_be_spent(client):
    response = add_record(client, amount=1000)

    assert response.status_code == 201
    assert response.get_json()["remaining_balance"] == "0.00"


def test_insufficient_funds(client):
    add_record(client, amount=900)

    response = add_record(client, amount="100.01")

    assert response.status_code == 400
    assert response.get_json() == {
        "error": "insufficient_funds",
        "message": "Insufficient account balance: 100.00 available, 100.01 required",
    }
    assert balance(client) == "100.00"
    assert client.get("/record/2").status_code == 404


def test_deleting_record_does_not_refund(client):
    add_record(client, amount=10)

    client.delete("/record/1")

    assert balance(client) == "990.00"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("5", "5.00"),
        ("1e2", "100.00"),
        ('"0.01"', "0.01"),
        ("2.500", "2.50"),
        ("999.99", "999.99"),
    ],
)
def test_amount_is_stored_exactly(client, raw, expected):
    data = f'{{"user_id": 1, "category_id": 1, "amount": {raw}}}'
    response = client.post("/record", data=data, content_type="application/json")

    assert response.status_code == 201
    assert response.get_json()["amount"] == expected


@pytest.mark.parametrize(
    "raw",
    ["0", "-5", "1.999", "true", "null", '"abc"', '""', "[]", "NaN", "Infinity"]
    + ['"NaN"', "1e999999", "1e-999999", "1000000000.01"]
    + ["1.0000000000000000000000000000000000000001"],
)
def test_invalid_amount(client, raw):
    data = f'{{"user_id": 1, "category_id": 1, "amount": {raw}}}'
    response = client.post("/record", data=data, content_type="application/json")

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"
    assert list(response.get_json()["errors"]) == ["amount"]
    assert balance(client) == "1000.00"


@pytest.mark.parametrize("field", ["user_id", "category_id"])
@pytest.mark.parametrize("value", [None, "1", True, 0, 1.5, 2147483648])
def test_invalid_reference(client, field, value):
    body = {"user_id": 1, "category_id": 1, "amount": 10, field: value}
    response = client.post("/record", json=body)

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"
    assert list(response.get_json()["errors"]) == [field]


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("user_id", "User with id 42 does not exist"),
        ("category_id", "Category with id 42 does not exist"),
    ],
)
def test_unknown_reference(client, field, message):
    body = {"user_id": 1, "category_id": 1, "amount": 10, field: 42}
    response = client.post("/record", json=body)

    assert response.status_code == 400
    assert response.get_json() == {"error": "invalid_request", "message": message}
    assert balance(client) == "1000.00"


def test_unknown_field_is_rejected(client):
    body = {"user_id": 1, "category_id": 1, "amount": 10, "created_at": "2020-01-01"}
    response = client.post("/record", json=body)

    assert response.status_code == 400
    assert list(response.get_json()["errors"]) == ["created_at"]


def test_delete_record(client):
    add_record(client)

    response = client.delete("/record/1")

    assert response.status_code == 204
    assert response.data == b""


@pytest.mark.parametrize("method", ["get", "delete"])
def test_missing_record(client, method):
    response = getattr(client, method)("/record/42")

    assert response.status_code == 404
    assert response.get_json()["error"] == "not_found"


def test_deleting_category_deletes_its_records(client):
    add_record(client, user_id=1, category_id=1)
    add_record(client, user_id=2, category_id=2)

    client.delete("/category/1")

    assert client.get("/record/1").status_code == 404
    assert client.get("/record/2").status_code == 200


@pytest.mark.parametrize(
    ("query", "expected_ids"),
    [
        ("user_id=1", [1, 2]),
        ("category_id=1", [1, 3]),
        ("user_id=1&category_id=1", [1]),
        ("user_id=2&category_id=2", []),
        ("user_id=42", []),
    ],
)
def test_filter_records(client, query, expected_ids):
    add_record(client, user_id=1, category_id=1)
    add_record(client, user_id=1, category_id=2)
    add_record(client, user_id=2, category_id=1)

    response = client.get(f"/record?{query}")

    assert response.status_code == 200
    assert [record["id"] for record in response.get_json()] == expected_ids


@pytest.mark.parametrize("path", ["/record", "/record?unknown=1"])
def test_filter_requires_at_least_one_parameter(client, path):
    response = client.get(path)

    assert response.status_code == 400
    assert response.get_json() == {
        "error": "invalid_request",
        "message": "Request validation failed",
        "errors": {"_schema": [FILTER_REQUIRED_MESSAGE]},
    }


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ("user_id=abc", "user_id"),
        ("user_id=", "user_id"),
        ("user_id=1.5", "user_id"),
        ("category_id=0", "category_id"),
        ("user_id=1&category_id=-1", "category_id"),
        ("user_id=2147483648", "user_id"),
    ],
)
def test_filter_rejects_invalid_parameter(client, query, field):
    response = client.get(f"/record?{query}")

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"
    assert list(response.get_json()["errors"]) == [field]
