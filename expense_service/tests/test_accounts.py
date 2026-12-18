from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import update

from app.models import Account, db
from tests.conftest import authorized_client


@pytest.fixture
def client(make_user):
    """Клієнт користувача Анни (id 1) без коштів; є глобальна категорія 1."""
    anna = make_user("anna")
    admin = make_user("admin", "admin")
    admin.post("/category/global", json={"name": "Food"})
    return anna


def deposit(client, amount, user_id=1):
    return client.post(f"/user/{user_id}/account/deposit", json={"amount": amount})


def test_new_user_has_empty_account(client):
    response = client.get("/user/1/account")

    assert response.status_code == 200
    assert response.get_json() == {"id": 1, "user_id": 1, "balance": "0.00"}


def test_deposit(client):
    first = deposit(client, "100.50")
    second = deposit(client, 0.5)

    assert first.status_code == 200
    assert first.get_json()["balance"] == "100.50"
    assert second.get_json() == {"id": 1, "user_id": 1, "balance": "101.00"}
    assert client.get("/user/1/account").get_json()["balance"] == "101.00"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"amount": 0},
        {"amount": -10},
        {"amount": "1.001"},
        {"amount": "abc"},
        {"amount": True},
        {"amount": 1000000001},
        {"amount": 10, "user_id": 2},
    ],
)
def test_invalid_deposit(client, body):
    response = client.post("/user/1/account/deposit", json=body)

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"
    assert response.get_json()["errors"]
    assert client.get("/user/1/account").get_json()["balance"] == "0.00"


def test_balance_limit(app, client):
    client.get("/user/1/account")  # рахунок створюється при першому зверненні
    with app.app_context():
        db.session.execute(update(Account).values(balance=Decimal("999999999999.98")))
        db.session.commit()

    response = deposit(client, "0.02")

    assert response.status_code == 400
    assert response.get_json()["error"] == "balance_limit_exceeded"
    assert deposit(client, "0.01").get_json()["balance"] == "999999999999.99"


@pytest.mark.parametrize("method", ["get", "post"])
def test_account_of_missing_user(make_user, method):
    admin = make_user("admin", "admin")
    response = getattr(admin, method)(
        "/user/42/account" + ("/deposit" if method == "post" else ""),
        json={"amount": 10},
    )

    assert response.status_code == 404
    assert response.get_json() == {
        "error": "not_found",
        "message": "User with id 42 not found",
    }


def test_account_of_deleted_user_is_not_found(client, make_user, fake_user_service):
    """Користувача видалили в User Service: рахунок лишився в БД, але недоступний."""
    deposit(client, 10)
    admin = make_user("root", "admin")

    fake_user_service.delete_user(1)

    assert admin.get("/user/1/account").status_code == 404
    assert deposit(admin, 10).status_code == 404


def test_concurrent_spending_never_overdraws(app, client):
    """10 паралельних витрат по 10 з рахунку на 50: пройдуть рівно 5."""
    deposit(client, 50)
    body = {"user_id": 1, "category_id": 1, "amount": 10}

    def spend(_):
        return (
            authorized_client(app, client.token).post("/record", json=body).status_code
        )

    with ThreadPoolExecutor(max_workers=10) as executor:
        statuses = list(executor.map(spend, range(10)))

    assert sorted(statuses) == [201] * 5 + [400] * 5
    assert client.get("/user/1/account").get_json()["balance"] == "0.00"
    assert len(client.get("/record?user_id=1").get_json()) == 5
