"""gRPC Interceptor авторизації: перевірка токена й ролей на рівні gRPC-викликів.

Для кожного виклику перехоплювач знаходить метод у карті method_roles:

- None - публічний метод, виклик проходить без перевірок;
- набір ролей - потрібен заголовок metadata "authorization: Bearer <token>"
  з дійсним токеном, власник якого має хоча б одну з цих ролей;
- методу немає в карті - виклик заборонено (deny by default), щоб новий
  метод не став публічним лише тому, що його забули додати.

Без токена або з недійсним токеном - UNAUTHENTICATED, без потрібної ролі -
PERMISSION_DENIED. Автор виклику доступний обробнику через current_caller().
"""

import contextvars
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import grpc

DENIED_MESSAGE = "Access denied by gRPC RBAC Interceptor"
MISSING_TOKEN_MESSAGE = "Missing 'authorization: Bearer <token>' metadata"


@dataclass(frozen=True)
class Caller:
    """Автор gRPC-виклику, встановлений за токеном з metadata."""

    id: int
    roles: frozenset[str]


Authenticate = Callable[[str], tuple[Caller | None, str]]

_caller: contextvars.ContextVar[Caller] = contextvars.ContextVar("grpc_caller")


def current_caller() -> Caller:
    """Автор поточного виклику. Доступний лише в методах, що вимагають ролей."""
    return _caller.get()


def bearer_token(metadata) -> str | None:
    """Токен із metadata "authorization: Bearer <token>" або None.

    Ключі gRPC metadata завжди в нижньому регістрі, схема Bearer - будь-яка.
    """
    value = dict(metadata or ()).get("authorization")
    if not isinstance(value, str):
        return None
    scheme, _, token = value.strip().partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        return None
    return token


def _rejecting_handler(handler, code, message):
    """Обробник, що замість методу одразу завершує виклик з помилкою."""

    def reject(_request, context):
        context.abort(code, message)

    return grpc.unary_unary_rpc_method_handler(
        reject,
        request_deserializer=handler.request_deserializer,
        response_serializer=handler.response_serializer,
    )


class RBACServerInterceptor(grpc.ServerInterceptor):
    def __init__(
        self,
        method_roles: Mapping[str, frozenset[str] | None],
        authenticate: Authenticate,
    ):
        self.method_roles = method_roles
        # token -> (Caller, "") або (None, причина); звертається до БД
        self.authenticate = authenticate

    def intercept_service(self, continuation, handler_call_details):
        handler = continuation(handler_call_details)
        if handler is None:
            return None  # невідомий метод: gRPC сам відповість UNIMPLEMENTED

        method = handler_call_details.method
        if method not in self.method_roles:
            return _rejecting_handler(
                handler, grpc.StatusCode.PERMISSION_DENIED, DENIED_MESSAGE
            )
        required_roles = self.method_roles[method]
        if required_roles is None:
            return handler
        if handler.unary_unary is None:
            # Потокові методи цей перехоплювач не підтримує, тож не пропускає
            return _rejecting_handler(
                handler, grpc.StatusCode.UNIMPLEMENTED, "Streaming is not supported"
            )

        token = bearer_token(handler_call_details.invocation_metadata)
        if token is None:
            return _rejecting_handler(
                handler, grpc.StatusCode.UNAUTHENTICATED, MISSING_TOKEN_MESSAGE
            )
        return self._guarded(handler, token, required_roles)

    def _guarded(self, handler, token, required_roles):
        """Обробник, що перевіряє токен і роль перед викликом методу.

        Перевірка звертається до БД, тому виконується вже в потоці обробника,
        а не в intercept_service, який gRPC викликає в потоці прийому запитів.
        """
        method = handler.unary_unary

        def guarded(request, context):
            caller, message = self.authenticate(token)
            if caller is None:
                context.abort(grpc.StatusCode.UNAUTHENTICATED, message)
            if not caller.roles & required_roles:
                context.abort(grpc.StatusCode.PERMISSION_DENIED, DENIED_MESSAGE)
            reset_token = _caller.set(caller)
            try:
                return method(request, context)
            finally:
                _caller.reset(reset_token)

        return grpc.unary_unary_rpc_method_handler(
            guarded,
            request_deserializer=handler.request_deserializer,
            response_serializer=handler.response_serializer,
        )
