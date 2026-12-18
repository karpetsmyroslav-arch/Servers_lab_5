"""gRPC-клієнт User Service (контракт proto/auth.proto).

Expense Service не має ключа підпису JWT і не має таблиці користувачів, тому
кожен токен і кожного користувача перевіряє синхронним gRPC-викликом:

- AuthService.ValidateToken - хто автор запиту (id і ролі);
- UserService.ValidateUser - чи існує користувач і чи може автор запиту
  змінювати його дані (перед створенням витрати, поповненням рахунку);
- UserService.GetUser - чи існує користувач і чи може автор запиту його бачити.

Клієнтський перехоплювач AuthMetadataClientInterceptor додає до кожного
виклику metadata "authorization: Bearer <токен автора HTTP-запиту>" і строк
очікування. Серверний RBACServerInterceptor у User Service перевіряє цей
токен і роль. Помилки gRPC перетворюються на ApiError з HTTP-статусом.
"""

import logging
import os
import threading
from collections import namedtuple
from dataclasses import dataclass

import grpc
from auth_grpc import auth_pb2, auth_pb2_grpc
from flask import current_app, g, has_app_context

from app.errors import ApiError

logger = logging.getLogger(__name__)

FORBIDDEN_MESSAGE = "Access denied: insufficient privileges"


@dataclass(frozen=True)
class TokenInfo:
    is_valid: bool
    user_id: int | None
    roles: frozenset[str]
    message: str


@dataclass(frozen=True)
class UserInfo:
    exists: bool
    role: str


def unauthorized(message, error="invalid_token"):
    """401 із заголовком WWW-Authenticate (RFC 6750)."""
    return ApiError(
        401, error, message, headers={"WWW-Authenticate": f'Bearer error="{error}"'}
    )


def forbidden():
    return ApiError(403, "forbidden", FORBIDDEN_MESSAGE)


def user_service_unavailable():
    return ApiError(503, "user_service_unavailable", "User Service is unavailable")


# --- Клієнтський перехоплювач -------------------------------------------------


class _CallDetails(
    namedtuple(
        "_CallDetails",
        (
            "method",
            "timeout",
            "metadata",
            "credentials",
            "wait_for_ready",
            "compression",
        ),
    ),
    grpc.ClientCallDetails,
):
    """Змінена копія параметрів виклику (оригінальні незмінні)."""


def request_token():
    """Access token поточного HTTP-запиту (його зберігає app/security.py)."""
    return g.get("access_token") if has_app_context() else None


class AuthMetadataClientInterceptor(grpc.UnaryUnaryClientInterceptor):
    """Передає токен автора запиту в gRPC Metadata і задає строк очікування.

    Явно передана metadata "authorization" не перезаписується.
    """

    def __init__(self, token_provider, timeout):
        self.token_provider = token_provider
        self.timeout = timeout

    def intercept_unary_unary(self, continuation, client_call_details, request):
        metadata = list(client_call_details.metadata or ())
        token = self.token_provider()
        if token and not any(key == "authorization" for key, _ in metadata):
            metadata.append(("authorization", f"Bearer {token}"))
        timeout = client_call_details.timeout
        details = _CallDetails(
            client_call_details.method,
            self.timeout if timeout is None else timeout,
            metadata,
            client_call_details.credentials,
            getattr(client_call_details, "wait_for_ready", None),
            getattr(client_call_details, "compression", None),
        )
        return continuation(details, request)


# --- Клієнт ------------------------------------------------------------------


class UserServiceClient:
    """Stubs AuthService і UserService поверх одного каналу HTTP/2.

    Канал створюється ліниво й окремо в кожному процесі: gunicorn запускає
    воркери через fork, а канали gRPC не можна переносити між процесами.
    """

    def __init__(self, target, timeout, token_provider=request_token):
        self.target = target
        self.timeout = timeout
        self.token_provider = token_provider
        self._lock = threading.Lock()
        self._pid = None
        self._channel = None
        self._auth = None
        self._users = None

    def _connect(self):
        with self._lock:
            if self._pid != os.getpid():
                channel = grpc.intercept_channel(
                    grpc.insecure_channel(self.target),
                    AuthMetadataClientInterceptor(self.token_provider, self.timeout),
                )
                self._auth = auth_pb2_grpc.AuthServiceStub(channel)
                self._users = auth_pb2_grpc.UserServiceStub(channel)
                self._channel = channel
                self._pid = os.getpid()

    def _call(self, stub_name, method, request):
        if self._pid != os.getpid():
            self._connect()
        stub = getattr(self, stub_name)
        try:
            return getattr(stub, method)(request)
        except grpc.RpcError as error:
            raise translate_error(method, error) from None

    def validate_token(self, token) -> TokenInfo:
        response = self._call(
            "_auth", "ValidateToken", auth_pb2.ValidateTokenRequest(token=token)
        )
        if not response.is_valid:
            return TokenInfo(False, None, frozenset(), response.message)
        return TokenInfo(True, int(response.user_id), frozenset(response.roles), "")

    def validate_user(self, user_id) -> UserInfo:
        response = self._call(
            "_users", "ValidateUser", auth_pb2.UserRequest(user_id=user_id)
        )
        return UserInfo(response.exists, response.role)

    def get_user(self, user_id) -> UserInfo:
        response = self._call(
            "_users", "GetUser", auth_pb2.UserRequest(user_id=user_id)
        )
        return UserInfo(response.exists, response.role)

    def is_available(self, timeout=1.0) -> bool:
        """Чи приймає User Service з'єднання (для /healthz/ready)."""
        with grpc.insecure_channel(self.target) as channel:
            try:
                grpc.channel_ready_future(channel).result(timeout=timeout)
            except grpc.FutureTimeoutError:
                return False
        return True


def translate_error(method, error: grpc.RpcError) -> ApiError:
    """Статус gRPC -> помилка API з відповідним HTTP-статусом."""
    code = error.code()
    if code == grpc.StatusCode.UNAUTHENTICATED:
        return unauthorized(error.details() or "Invalid access token")
    if code == grpc.StatusCode.PERMISSION_DENIED:
        return forbidden()
    if code in (grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED):
        logger.warning("User Service %s failed: %s", method, code.name)
        return user_service_unavailable()
    logger.error("User Service %s failed: %s %s", method, code.name, error.details())
    return ApiError(
        502, "bad_gateway", f"Unexpected response from User Service: {code.name}"
    )


def init_user_client(app):
    app.extensions["user_service"] = UserServiceClient(
        app.config["USER_SERVICE_GRPC_TARGET"],
        app.config["USER_SERVICE_TIMEOUT_SECONDS"],
    )


def user_service() -> UserServiceClient:
    return current_app.extensions["user_service"]
