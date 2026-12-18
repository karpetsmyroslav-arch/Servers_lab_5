"""JSON-RPC 2.0 over HTTP: POST /rpc, поодинокі та пакетні запити.

Перевіряє приклади зі специфікації (https://www.jsonrpc.org/specification,
розділ 7) і приклад з технічного завдання.
"""

import json

import pytest

ANNA, PETRO, ADMIN, AUDITOR = 1, 2, 3, 4


@pytest.fixture
def actors(make_user):
    """anna (1), petro (2), admin (3), auditor (4); глобальні категорії 1-3;
    в Анни на рахунку 1000."""
    actors = {
        "anna": make_user("anna"),
        "petro": make_user("petro"),
        "admin": make_user("admin", "admin"),
        "auditor": make_user("auditor", "auditor"),
    }
    admin = actors["admin"]
    for name in ("Food", "Transport", "Fun"):
        admin.post("/category/global", json={"name": name})
    admin.post(f"/user/{ANNA}/account/deposit", json={"amount": 1000})
    return actors


def call(method, params=None, request_id=1):
    body = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = params
    if request_id is not None:
        body["id"] = request_id
    return body


def rpc(client, payload):
    response = client.post("/rpc", json=payload)
    assert response.status_code == 200
    assert response.is_json
    return response.get_json()


def raw_rpc(client, data):
    response = client.post("/rpc", data=data, content_type="application/json")
    assert response.status_code == 200
    return response.get_json()


def error_of(body):
    assert "result" not in body
    return body["error"]


# --- Приклад з технічного завдання -------------------------------------------


def test_batch_example_from_assignment(actors):
    payload = [
        call("create_record", {"user_id": 1, "category_id": 2, "amount": 100.0}, 1),
        call("create_record", {"user_id": 1, "category_id": 3, "amount": 45.5}, 2),
    ]

    body = rpc(actors["anna"], payload)

    assert [(item["id"], item["result"]["record_id"]) for item in body] == [
        (1, 1),
        (2, 2),
    ]
    assert all(item["jsonrpc"] == "2.0" for item in body)
    assert all(item["result"]["status"] == "created" for item in body)
    assert body[1]["result"]["remaining_balance"] == "854.50"


def test_single_create_record(actors):
    body = rpc(
        actors["anna"], call("create_record", {"category_id": 1, "amount": "9.99"}, 7)
    )

    result = body.pop("result")
    assert body == {"jsonrpc": "2.0", "id": 7}
    assert result.pop("created_at")
    assert result == {
        "record_id": 1,
        "status": "created",
        "user_id": ANNA,
        "category_id": 1,
        "amount": "9.99",
        "remaining_balance": "990.01",
    }
    # Той самий запис видно через REST
    assert actors["anna"].get("/record/1").get_json()["amount"] == "9.99"


# --- Усі методи --------------------------------------------------------------


def test_all_methods(actors):
    anna, admin = actors["anna"], actors["admin"]
    payload = [
        call("create_category", {"name": "Хобі"}, "a"),
        call("create_record", {"category_id": 4, "amount": 10}, "b"),
        call("get_record", {"id": 1}, "c"),
        call("find_records", {"category_id": 4}, "d"),
        call("get_account", {"user_id": ANNA}, "e"),
        call("deposit", {"user_id": ANNA, "amount": "0.50"}, "f"),
        call("list_categories", None, "g"),
        call("delete_record", {"id": 1}, "h"),
        call("delete_category", {"id": 4}, "i"),
    ]

    results = {
        item["id"]: item.get("result", item.get("error")) for item in rpc(anna, payload)
    }

    assert results["a"] == {"id": 4, "name": "Хобі", "owner_id": ANNA}
    assert results["b"]["record_id"] == 1
    assert results["c"]["id"] == 1
    assert [record["id"] for record in results["d"]] == [1]
    assert results["e"] == {"id": 1, "user_id": ANNA, "balance": "990.00"}
    assert results["f"]["balance"] == "990.50"
    assert [category["name"] for category in results["g"]] == [
        "Food",
        "Transport",
        "Fun",
        "Хобі",
    ]
    assert results["h"] == {"record_id": 1, "status": "deleted"}
    assert results["i"] == {"category_id": 4, "status": "deleted"}

    global_category = rpc(admin, call("create_global_category", {"name": "Bills"}))
    assert global_category["result"] == {"id": 5, "name": "Bills", "owner_id": None}


# --- Batch -------------------------------------------------------------------


def test_batch_mixes_results_and_errors(actors):
    """Помилка одного виклику не скасовує інших: кожен - окрема транзакція."""
    payload = [
        call("create_record", {"category_id": 1, "amount": 600}, 1),
        call("create_record", {"category_id": 1, "amount": 600}, 2),  # бракує коштів
        call("create_record", {"category_id": 1, "amount": 400}, 3),
    ]

    body = rpc(actors["anna"], payload)

    assert body[0]["result"]["remaining_balance"] == "400.00"
    assert error_of(body[1]) == {
        "code": -32000,
        "message": "Insufficient account balance: 400.00 available, 600.00 required",
        "data": {"error": "insufficient_funds"},
    }
    assert body[2]["result"]["remaining_balance"] == "0.00"
    assert actors["anna"].get(f"/user/{ANNA}/account").get_json()["balance"] == "0.00"


def test_batch_validates_token_once(actors, fake_user_service):
    fake_user_service.calls.clear()
    payload = [call("list_categories", None, i) for i in range(5)]

    assert len(rpc(actors["anna"], payload)) == 5
    assert len(fake_user_service.calls_to("ValidateToken")) == 1


def test_batch_example_from_specification(actors):
    """Специфікація, розділ 7: rpc call Batch (методи замінено на наші)."""
    data = """[
        {"jsonrpc": "2.0", "method": "list_categories", "id": "1"},
        {"jsonrpc": "2.0", "method": "get_account", "params": {"user_id": 1}},
        {"jsonrpc": "2.0", "method": "get_record", "params": {"id": 42}, "id": "2"},
        {"foo": "boo"},
        {"jsonrpc": "2.0", "method": "foo.get", "params": {"name": "me"}, "id": "5"},
        {"jsonrpc": "2.0", "method": "find_records", "id": "9"}
    ]"""

    body = raw_rpc(actors["anna"], data)

    assert [item["id"] for item in body] == ["1", "2", None, "5", "9"]
    assert len(body[0]["result"]) == 3
    assert error_of(body[1])["code"] == -32004
    assert error_of(body[2]) == {"code": -32600, "message": "Invalid Request"}
    assert error_of(body[3]) == {
        "code": -32601,
        "message": "Method not found",
        "data": {"method": "foo.get"},
    }
    assert body[4]["result"] == []


def test_batch_of_notifications_returns_nothing(actors):
    payload = [
        call("deposit", {"user_id": ANNA, "amount": 5}, None),
        call("deposit", {"user_id": ANNA, "amount": 5}, None),
    ]

    response = actors["anna"].post("/rpc", json=payload)

    assert response.status_code == 204
    assert response.data == b""
    # Сповіщення виконуються, хоч відповіді на них немає
    assert actors["anna"].get(f"/user/{ANNA}/account").get_json()["balance"] == (
        "1010.00"
    )


def test_single_notification_returns_nothing(actors):
    response = actors["anna"].post("/rpc", json=call("unknown", None, None))

    assert response.status_code == 204


def test_failed_notification_in_batch_is_silent(actors):
    payload = [
        call("create_record", {"category_id": 99, "amount": 1}, None),
        call("list_categories", None, 1),
    ]

    body = rpc(actors["anna"], payload)

    assert [item["id"] for item in body] == [1]


def test_empty_batch(client):
    assert rpc(client, []) == {
        "jsonrpc": "2.0",
        "error": {"code": -32600, "message": "Invalid Request"},
        "id": None,
    }


def test_batch_of_invalid_items(client):
    """Специфікація: rpc call with invalid Batch [1,2,3]."""
    body = rpc(client, [1, 2, 3])

    assert (
        body
        == [
            {
                "jsonrpc": "2.0",
                "error": {"code": -32600, "message": "Invalid Request"},
                "id": None,
            }
        ]
        * 3
    )


def test_batch_size_is_limited(actors):
    payload = [call("list_categories", None, i) for i in range(51)]

    body = rpc(actors["anna"], payload)

    assert error_of(body)["code"] == -32600
    assert "limited to 50" in error_of(body)["message"]


# --- Помилки протоколу -------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [
        '{"jsonrpc": "2.0", "method": "foobar, "params": "bar", "baz]',
        "",
        "[",
        '[{"jsonrpc": "2.0", "method": "list_categories", "id": 1},{"jsonrpc"',
    ],
)
def test_parse_error(client, data):
    assert raw_rpc(client, data) == {
        "jsonrpc": "2.0",
        "error": {"code": -32700, "message": "Parse error"},
        "id": None,
    }


def test_invalid_utf8_is_parse_error(client):
    body = raw_rpc(client, b'{"jsonrpc": "2.0", "method": "\xff", "id": 1}')

    assert error_of(body)["code"] == -32700


@pytest.mark.parametrize(
    ("payload", "reply_id"),
    [
        ({"jsonrpc": "2.0", "method": 1, "params": "bar"}, None),
        ({"jsonrpc": "1.0", "method": "list_categories", "id": 1}, 1),
        ({"method": "list_categories", "id": 1}, 1),
        ({"jsonrpc": "2.0", "id": 1}, 1),
        ({"jsonrpc": "2.0", "method": "list_categories", "params": "x", "id": 1}, 1),
        ({"jsonrpc": "2.0", "method": "list_categories", "params": None, "id": 1}, 1),
        ({"jsonrpc": "2.0", "method": "list_categories", "id": True}, None),
        ({"jsonrpc": "2.0", "method": "list_categories", "id": [1]}, None),
        ({"jsonrpc": "2.0", "method": "list_categories", "id": {"a": 1}}, None),
        ("just a string", None),
        (42, None),
        (None, None),
    ],
)
def test_invalid_request(client, payload, reply_id):
    body = raw_rpc(client, json.dumps(payload))

    assert body == {
        "jsonrpc": "2.0",
        "error": {"code": -32600, "message": "Invalid Request"},
        "id": reply_id,
    }


@pytest.mark.parametrize(
    ("raw_id", "expected"),
    [
        ('"abc"', "abc"),
        ("0", 0),
        ("-7", -7),
        ("1e2", 100),
        ("1.5", 1.5),
        ("null", None),
    ],
)
def test_response_echoes_id(actors, raw_id, expected):
    data = f'{{"jsonrpc": "2.0", "method": "list_categories", "id": {raw_id}}}'

    body = raw_rpc(actors["anna"], data)

    assert "result" in body
    assert body["id"] == expected


def test_method_not_found(actors):
    body = rpc(actors["anna"], call("drop_database", {}))

    assert error_of(body) == {
        "code": -32601,
        "message": "Method not found",
        "data": {"method": "drop_database"},
    }


def test_positional_params_are_not_supported(actors):
    body = rpc(actors["anna"], call("get_record", [1]))

    assert error_of(body)["code"] == -32602


def test_get_is_not_allowed(client):
    response = client.get("/rpc")

    assert response.status_code == 405


# --- Невалідні параметри (-32602) --------------------------------------------


@pytest.mark.parametrize(
    ("method", "params", "field"),
    [
        ("create_record", {"category_id": 1}, "amount"),
        ("create_record", {"category_id": "1", "amount": 1}, "category_id"),
        ("create_record", {"category_id": 1, "amount": "1.999"}, "amount"),
        ("create_record", {"category_id": 1, "amount": 1, "extra": 1}, "extra"),
        ("get_record", {}, "id"),
        ("get_record", {"id": "1"}, "id"),
        ("get_record", {"id": 0}, "id"),
        ("find_records", {"user_id": "1"}, "user_id"),
        ("find_records", {"unknown": 1}, "unknown"),
        ("list_categories", {"x": 1}, "x"),
        ("create_category", {"name": ""}, "name"),
        ("get_account", {}, "user_id"),
        ("deposit", {"user_id": ANNA, "amount": -1}, "amount"),
        ("deposit", {"user_id": ANNA}, "amount"),
    ],
)
def test_invalid_params(actors, method, params, field):
    body = rpc(actors["anna"], call(method, params))

    error = error_of(body)
    assert error["code"] == -32602
    assert error["message"] == "Invalid params"
    assert error["data"]["error"] == "invalid_request"
    assert list(error["data"]["errors"]) == [field]


@pytest.mark.parametrize(
    ("params", "message"),
    [
        (
            {"user_id": PETRO, "category_id": 1, "amount": 1},
            "User with id 2 does not exist",
        ),
        ({"category_id": 99, "amount": 1}, "Category with id 99 does not exist"),
    ],
)
def test_unknown_reference_is_invalid_params(actors, params, message):
    error = error_of(rpc(actors["anna"], call("create_record", params)))

    assert error == {
        "code": -32602,
        "message": message,
        "data": {"error": "invalid_request"},
    }


# --- Доступ (-32001, -32003, -32004) -----------------------------------------


def test_without_token_every_call_is_unauthorized(client):
    body = rpc(
        client, [call("list_categories", None, 1), call("get_record", {"id": 1}, 2)]
    )

    for item in body:
        assert error_of(item) == {
            "code": -32001,
            "message": "Missing Authorization Header",
            "data": {"error": "unauthorized"},
        }


def test_invalid_token(actors):
    client = actors["anna"].application.test_client()

    body = client.post(
        "/rpc",
        json=call("get_record", {"id": "not even valid"}),
        headers={"Authorization": "Bearer forged"},
    ).get_json()

    # Аутентифікація перевіряється раніше за params
    assert error_of(body)["code"] == -32001
    assert error_of(body)["data"] == {"error": "invalid_token"}


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("create_record", {"user_id": ANNA, "category_id": 1, "amount": 1}),
        ("create_category", {"name": "X"}),
        ("create_global_category", {"name": "X"}),
        ("delete_category", {"id": 1}),
        ("deposit", {"user_id": ANNA, "amount": 1}),
    ],
)
def test_auditor_cannot_write(actors, method, params):
    error = error_of(rpc(actors["auditor"], call(method, params)))

    assert error == {
        "code": -32003,
        "message": "Access denied: insufficient privileges",
        "data": {"error": "forbidden"},
    }


def test_user_cannot_create_global_category(actors):
    assert (
        error_of(rpc(actors["anna"], call("create_global_category", {"name": "X"})))[
            "code"
        ]
        == -32003
    )


def test_foreign_data_is_not_found(actors):
    actors["anna"].post("/record", json={"category_id": 1, "amount": 1})
    petro = actors["petro"]

    body = rpc(
        petro,
        [
            call("get_record", {"id": 1}, 1),
            call("get_account", {"user_id": ANNA}, 2),
            call("find_records", {"user_id": ANNA}, 3),
        ],
    )

    assert [error_of(item)["code"] for item in body] == [-32004] * 3


def test_admin_creates_record_for_any_user(actors):
    body = rpc(
        actors["admin"],
        call("create_record", {"user_id": ANNA, "category_id": 1, "amount": 1}),
    )

    assert body["result"]["user_id"] == ANNA


def test_user_service_unavailable(app, clean_db):
    from app import create_app
    from tests.conftest import authorized_client, make_test_config

    offline = create_app(
        make_test_config("127.0.0.1:1") | {"USER_SERVICE_TIMEOUT_SECONDS": 1}
    )

    body = (
        authorized_client(offline, "x")
        .post("/rpc", json=call("list_categories"))
        .get_json()
    )

    assert error_of(body) == {
        "code": -32050,
        "message": "User Service is unavailable",
        "data": {"error": "user_service_unavailable"},
    }


def test_internal_error_is_hidden(actors, monkeypatch):
    from app import services

    def broken():
        raise ZeroDivisionError("secret details")

    monkeypatch.setattr(services, "list_categories", broken)

    body = rpc(actors["anna"], call("list_categories"))

    assert error_of(body) == {"code": -32603, "message": "Internal error"}
    assert "secret" not in json.dumps(body)
