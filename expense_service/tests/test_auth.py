"""Аутентифікація через User Service: gRPC-виклики, metadata, помилки зв'язку."""

import grpc
import pytest

from app import create_app
from app.user_client import AuthMetadataClientInterceptor, translate_error
from tests.conftest import authorized_client, make_test_config


def assert_unauthorized(response, error="invalid_token"):
    assert response.status_code == 401
    assert response.get_json()["error"] == error
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


# --- Приклад з технічного завдання лабораторної №4 -----------------------------


def test_rbac_forbidden_access(client, user_jwt_header):
    # Звичайний user намагається викликати admin-маршрут
    response = client.post(
        "/category/global", headers=user_jwt_header, json={"name": "Global"}
    )
    assert response.status_code == 403
    assert response.json["error"] == "forbidden"


# --- 401 ---------------------------------------------------------------------


def test_request_without_token(client, fake_user_service):
    response = client.get("/category")

    assert_unauthorized(response, "unauthorized")
    assert response.get_json()["message"] == "Missing Authorization Header"
    # Без токена немає чого перевіряти: User Service не викликається
    assert fake_user_service.calls == []


@pytest.mark.parametrize("header", ["Token abc", "Bearer", "Bearer  ", "Basic YQ=="])
def test_malformed_authorization_header(client, header):
    response = client.get("/category", headers={"Authorization": header})

    assert_unauthorized(response, "unauthorized")


def test_invalid_token_message_comes_from_user_service(client):
    response = authorized_client(client.application, "forged").get("/category")

    assert_unauthorized(response)
    assert response.get_json()["message"] == "Invalid access token: fake"


def test_token_of_deleted_user(user, fake_user_service):
    fake_user_service.delete_user(user.user_id)

    assert_unauthorized(user.get("/category"))


def protected_routes(app):
    for rule in app.url_map.iter_rules():
        if rule.endpoint.startswith("health.") or rule.endpoint in {
            "static",
            "jsonrpc.rpc_endpoint",
        }:
            continue
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            path = rule.rule
            for argument in rule.arguments:
                path = path.replace(f"<id:{argument}>", "1")
            yield method, path


def test_every_rest_route_requires_token(app, client):
    """Усі REST-маршрути, крім healthz, вимагають токен (/rpc - test_jsonrpc.py)."""
    routes = sorted(protected_routes(app))
    assert len(routes) == 10  # новий маршрут - додайте його сюди свідомо

    for method, path in routes:
        response = client.open(path, method=method, json={})
        assert response.status_code == 401, (method, path)


# --- gRPC-виклики та metadata ------------------------------------------------


def test_token_is_validated_through_grpc(user, fake_user_service):
    user.get("/category")

    [(_, request, _)] = fake_user_service.calls_to("ValidateToken")
    assert request.token == user.token


def test_create_record_validates_user_with_token_in_metadata(
    admin, user, fake_user_service
):
    """Діаграма послідовності: ValidateUser(user_id) + metadata authorization."""
    admin.post("/category/global", json={"name": "Food"})
    admin.post(f"/user/{user.user_id}/account/deposit", json={"amount": 10})
    fake_user_service.calls.clear()

    response = admin.post(
        "/record", json={"user_id": user.user_id, "category_id": 1, "amount": 5}
    )

    assert response.status_code == 201
    [(_, request, metadata)] = fake_user_service.calls_to("ValidateUser")
    assert request.user_id == user.user_id
    assert metadata["authorization"] == f"Bearer {admin.token}"
    assert [call[0] for call in fake_user_service.calls] == [
        "ValidateToken",
        "ValidateUser",
    ]


def test_record_for_unknown_user_is_rejected_by_user_service(admin, fake_user_service):
    admin.post("/category/global", json={"name": "Food"})

    response = admin.post(
        "/record", json={"user_id": 42, "category_id": 1, "amount": 1}
    )

    assert response.status_code == 400
    assert response.get_json()["message"] == "User with id 42 does not exist"
    assert fake_user_service.calls_to("ValidateUser")[-1][1].user_id == 42


def test_auditor_is_stopped_before_grpc_user_check(auditor, fake_user_service):
    response = auditor.post(
        "/record", json={"user_id": 1, "category_id": 1, "amount": 1}
    )

    assert response.status_code == 403
    assert fake_user_service.calls_to("ValidateUser") == []


def test_auditor_reads_foreign_account_via_get_user(auditor, user, fake_user_service):
    response = auditor.get(f"/user/{user.user_id}/account")

    assert response.status_code == 200
    [(_, request, metadata)] = fake_user_service.calls_to("GetUser")
    assert request.user_id == user.user_id
    assert metadata["authorization"] == f"Bearer {auditor.token}"


def test_own_account_needs_no_user_lookup(user, fake_user_service):
    """Власник токена існує: це щойно підтвердив ValidateToken."""
    user.get(f"/user/{user.user_id}/account")

    assert [call[0] for call in fake_user_service.calls] == ["ValidateToken"]


# --- User Service недоступний ------------------------------------------------


@pytest.fixture
def offline_app(app):
    """Застосунок, у якого User Service за адресою, де ніхто не слухає."""
    return create_app(
        make_test_config("127.0.0.1:1") | {"USER_SERVICE_TIMEOUT_SECONDS": 1}
    )


def test_user_service_unavailable(offline_app, clean_db):
    response = authorized_client(offline_app, "any").get("/category")

    assert response.status_code == 503
    assert response.get_json() == {
        "error": "user_service_unavailable",
        "message": "User Service is unavailable",
    }


class FakeRpcError(grpc.RpcError):
    def __init__(self, code, details="details"):
        self._code, self._details = code, details

    def code(self):
        return self._code

    def details(self):
        return self._details


@pytest.mark.parametrize(
    ("code", "status", "error"),
    [
        (grpc.StatusCode.UNAUTHENTICATED, 401, "invalid_token"),
        (grpc.StatusCode.PERMISSION_DENIED, 403, "forbidden"),
        (grpc.StatusCode.UNAVAILABLE, 503, "user_service_unavailable"),
        (grpc.StatusCode.DEADLINE_EXCEEDED, 503, "user_service_unavailable"),
        (grpc.StatusCode.INTERNAL, 502, "bad_gateway"),
        (grpc.StatusCode.UNIMPLEMENTED, 502, "bad_gateway"),
    ],
)
def test_grpc_status_to_http_status(code, status, error):
    api_error = translate_error("GetUser", FakeRpcError(code))

    assert (api_error.status, api_error.error) == (status, error)


# --- Клієнтський перехоплювач ------------------------------------------------


class Details:
    method = "/auth.UserService/GetUser"
    credentials = None
    wait_for_ready = None
    compression = None

    def __init__(self, metadata=None, timeout=None):
        self.metadata = metadata
        self.timeout = timeout


def intercept(token, details):
    interceptor = AuthMetadataClientInterceptor(lambda: token, timeout=3)
    return interceptor.intercept_unary_unary(
        lambda new_details, request: new_details, details, request=None
    )


def test_client_interceptor_adds_token_and_deadline():
    details = intercept("abc", Details())

    assert details.metadata == [("authorization", "Bearer abc")]
    assert details.timeout == 3
    assert details.method == "/auth.UserService/GetUser"


def test_client_interceptor_without_token():
    assert intercept(None, Details()).metadata == []


def test_client_interceptor_keeps_explicit_values():
    details = intercept(
        "abc", Details(metadata=[("authorization", "Bearer other")], timeout=10)
    )

    assert details.metadata == [("authorization", "Bearer other")]
    assert details.timeout == 10
