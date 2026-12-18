"""gRPC API User Service: AuthService.ValidateToken, UserService і RBAC-перехоплювач.

Виклики йдуть через справжній gRPC-сервер (HTTP/2, protobuf) на вільному
порту з тими самими stubs, якими користується Expense Service.
"""

from datetime import timedelta

import grpc
import jwt as pyjwt
import pytest
from auth_grpc import auth_pb2
from flask_jwt_extended import create_access_token

from app.grpc_server import METHOD_ROLES
from app.interceptors import (
    DENIED_MESSAGE,
    MISSING_TOKEN_MESSAGE,
    RBACServerInterceptor,
    bearer_token,
)
from app.models import Role
from tests.conftest import bearer, issue_token


def rpc_error(call):
    with pytest.raises(grpc.RpcError) as error:
        call()
    return error.value


# --- AuthService.ValidateToken -----------------------------------------------


def validate(auth_stub, token):
    return auth_stub.ValidateToken(auth_pb2.ValidateTokenRequest(token=token))


def test_valid_token(auth_stub, user):
    response = validate(auth_stub, user.token)

    assert response.is_valid
    assert response.user_id == str(user.user_id)
    assert list(response.roles) == ["user"]
    assert response.message == ""


@pytest.mark.parametrize("role", list(Role))
def test_token_carries_role_from_database(auth_stub, make_user, role):
    client = make_user("someone", role)

    assert list(validate(auth_stub, client.token).roles) == [role]


def test_token_from_login_is_valid(auth_stub, client):
    client.post("/register", json={"username": "anna", "password": "password123"})
    login = client.post("/login", json={"username": "anna", "password": "password123"})

    assert validate(auth_stub, login.get_json()["access_token"]).is_valid


@pytest.mark.parametrize(
    ("token", "message"),
    [
        ("", "Missing access token"),
        ("garbage", "Invalid access token: Not enough segments"),
        ("abc.def.ghi", "Invalid access token: Invalid header string"),
    ],
)
def test_invalid_token(auth_stub, token, message):
    response = validate(auth_stub, token)

    assert not response.is_valid
    assert response.message.startswith(message)
    assert response.user_id == ""
    assert list(response.roles) == []


def test_validate_token_is_public(auth_stub, user):
    """Метод публічний: перевіряється токен з тіла, metadata не потрібна."""
    assert auth_stub.ValidateToken(
        auth_pb2.ValidateTokenRequest(token=user.token), metadata=()
    ).is_valid


def test_token_signed_with_another_key(auth_stub, user):
    payload = pyjwt.decode(user.token, options={"verify_signature": False})
    forged = pyjwt.encode(payload, "another-secret-key-0123456789abcdef")

    response = validate(auth_stub, forged)

    assert not response.is_valid
    assert "Signature verification failed" in response.message


def test_unsigned_token(auth_stub, user):
    payload = pyjwt.decode(user.token, options={"verify_signature": False})

    assert not validate(auth_stub, pyjwt.encode(payload, None, "none")).is_valid


def test_expired_token(app, auth_stub, user):
    with app.app_context():
        token = create_access_token(
            identity=str(user.user_id),
            additional_claims={"roles": ["user"]},
            expires_delta=timedelta(seconds=-1),
        )

    response = validate(auth_stub, token)

    assert not response.is_valid
    assert response.message == "Access token has expired"


def test_token_of_deleted_user(auth_stub, admin, user):
    admin.delete(f"/user/{user.user_id}")

    response = validate(auth_stub, user.token)

    assert not response.is_valid
    assert response.message == "Access token is no longer valid, please log in again"


def test_token_after_role_change(auth_stub, admin, user):
    admin.patch(f"/user/{user.user_id}/role", json={"role": "admin"})

    assert not validate(auth_stub, user.token).is_valid


# --- UserService: ValidateUser і GetUser --------------------------------------


@pytest.fixture
def people(make_user):
    """admin (1), auditor (2), anna (3), petro (4)."""
    return {
        "admin": make_user("admin", Role.ADMIN),
        "auditor": make_user("auditor", Role.AUDITOR),
        "anna": make_user("anna"),
        "petro": make_user("petro"),
    }


def call(stub, method, user_id, token):
    return getattr(stub, method)(
        auth_pb2.UserRequest(user_id=user_id), metadata=bearer(token)
    )


@pytest.mark.parametrize(
    ("method", "actor", "user_id", "exists"),
    [
        # ValidateUser (зміна даних): user - лише себе, admin - будь-кого
        ("ValidateUser", "anna", 3, True),
        ("ValidateUser", "anna", 4, False),
        ("ValidateUser", "admin", 4, True),
        ("ValidateUser", "admin", 99, False),
        # GetUser (читання): user - лише себе, auditor і admin - будь-кого
        ("GetUser", "anna", 3, True),
        ("GetUser", "anna", 1, False),
        ("GetUser", "auditor", 4, True),
        ("GetUser", "auditor", 99, False),
        ("GetUser", "admin", 2, True),
    ],
)
def test_user_lookup(user_stub, people, method, actor, user_id, exists):
    response = call(user_stub, method, user_id, people[actor].token)

    assert response.exists is exists
    assert response.user_id == user_id


def test_user_lookup_returns_role(user_stub, people):
    response = call(user_stub, "GetUser", 2, people["admin"].token)

    assert (response.exists, response.role) == (True, "auditor")


@pytest.mark.parametrize("user_id", [0, -1, 2**31, 2**62])
def test_user_id_out_of_range(user_stub, people, user_id):
    assert not call(user_stub, "GetUser", user_id, people["admin"].token).exists


def test_auditor_cannot_validate_user_for_writing(user_stub, people):
    """Перехоплювач не пускає аудитора до ValidateUser: він лише читає."""
    error = rpc_error(
        lambda: call(user_stub, "ValidateUser", 3, people["auditor"].token)
    )

    assert error.code() == grpc.StatusCode.PERMISSION_DENIED
    assert error.details() == DENIED_MESSAGE


@pytest.mark.parametrize("method", ["ValidateUser", "GetUser"])
@pytest.mark.parametrize(
    "metadata",
    [
        (),
        (("authorization", ""),),
        (("authorization", "Bearer"),),
        (("authorization", "Basic YW5uYTpwYXNz"),),
        (("x-token", "abc"),),
    ],
)
def test_user_service_requires_token_metadata(user_stub, people, method, metadata):
    error = rpc_error(
        lambda: getattr(user_stub, method)(
            auth_pb2.UserRequest(user_id=3), metadata=metadata
        )
    )

    assert error.code() == grpc.StatusCode.UNAUTHENTICATED
    assert error.details() == MISSING_TOKEN_MESSAGE


@pytest.mark.parametrize("method", ["ValidateUser", "GetUser"])
def test_user_service_rejects_invalid_token(user_stub, people, method):
    error = rpc_error(lambda: call(user_stub, method, 3, "abc.def.ghi"))

    assert error.code() == grpc.StatusCode.UNAUTHENTICATED
    assert error.details().startswith("Invalid access token")


def test_user_service_rejects_token_of_deleted_user(user_stub, people):
    people["admin"].delete("/user/3")

    error = rpc_error(lambda: call(user_stub, "GetUser", 3, people["anna"].token))

    assert error.code() == grpc.StatusCode.UNAUTHENTICATED


def test_bearer_scheme_is_case_insensitive(user_stub, people):
    metadata = (("authorization", f"bearer {people['anna'].token}"),)

    response = user_stub.GetUser(auth_pb2.UserRequest(user_id=3), metadata=metadata)

    assert response.exists


def test_token_issued_without_login_works(app, user_stub, people):
    """Перехоплювач перевіряє підпис і власника, а не те, як отримано токен."""
    with app.app_context():
        token = issue_token(app, type("U", (), {"id": 1, "role": "admin"})())

    assert call(user_stub, "GetUser", 4, token).exists


# --- RBACServerInterceptor окремо від сервісів ---------------------------------


def test_every_method_has_access_rule():
    """Кожен метод з контракту описано в карті ролей; публічний лише ValidateToken."""
    services = auth_pb2.DESCRIPTOR.services_by_name
    methods = {
        f"/{service.full_name}/{method.name}"
        for service in services.values()
        for method in service.methods
    }

    assert set(METHOD_ROLES) == methods
    assert [name for name, roles in METHOD_ROLES.items() if roles is None] == [
        "/auth.AuthService/ValidateToken"
    ]


class FakeHandler:
    unary_unary = staticmethod(lambda request, context: "called")
    request_deserializer = None
    response_serializer = None


class Details:
    def __init__(self, method, metadata=()):
        self.method = method
        self.invocation_metadata = metadata


class AbortingContext:
    def abort(self, code, details):
        raise RuntimeError(code, details)


def run(interceptor, method, metadata=()):
    handler = interceptor.intercept_service(
        lambda details: FakeHandler(), Details(method, metadata)
    )
    return handler.unary_unary(None, AbortingContext())


def test_method_missing_from_map_is_denied():
    interceptor = RBACServerInterceptor({}, authenticate=None)

    with pytest.raises(RuntimeError) as error:
        run(interceptor, "/auth.UserService/DeleteEverything")

    assert error.value.args == (grpc.StatusCode.PERMISSION_DENIED, DENIED_MESSAGE)


def test_public_method_skips_authentication():
    def authenticate(_token):
        raise AssertionError("must not be called")

    interceptor = RBACServerInterceptor({"/x/Public": None}, authenticate)

    assert run(interceptor, "/x/Public") == "called"


@pytest.mark.parametrize(
    ("value", "token"),
    [
        ("Bearer abc", "abc"),
        ("bearer abc", "abc"),
        ("  Bearer   abc  ", "abc"),
        ("Bearer", None),
        ("Token abc", None),
        (b"Bearer abc", None),  # бінарна metadata (-bin) не є токеном
    ],
)
def test_bearer_token(value, token):
    assert bearer_token((("authorization", value),)) == token
