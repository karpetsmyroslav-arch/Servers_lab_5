"""gRPC API User Service за контрактом proto/auth.proto.

AuthService.ValidateToken - публічний: перевіряє токен з тіла запиту.
UserService.ValidateUser і UserService.GetUser захищені RBACServerInterceptor:
токен автора виклику передається в metadata "authorization: Bearer <token>".
"""

from concurrent import futures

import grpc
from auth_grpc import auth_pb2, auth_pb2_grpc

from app.interceptors import Caller, RBACServerInterceptor, current_caller
from app.models import User, db
from app.schemas import MAX_ID
from app.security import ALL_ROLES, READ_ALL_ROLES, WRITE_ROLES, validate_token

# Ролі, яким дозволено кожен метод; None - публічний метод
METHOD_ROLES = {
    "/auth.AuthService/ValidateToken": None,
    # Перевірка перед зміною даних користувача: аудитор лише читає
    "/auth.UserService/ValidateUser": frozenset(WRITE_ROLES),
    "/auth.UserService/GetUser": frozenset(ALL_ROLES),
}


def can_access(caller: Caller, user_id: int) -> bool:
    """Звичайний користувач має доступ лише до себе, аудитор та адмін - до всіх.

    Аудитор до ValidateUser не допускається перехоплювачем, тож для цього
    методу правило означає: user - лише себе, admin - будь-кого.
    """
    return bool(caller.roles & frozenset(READ_ALL_ROLES)) or caller.id == user_id


class AuthServicer(auth_pb2_grpc.AuthServiceServicer):
    def __init__(self, app):
        self.app = app

    def ValidateToken(self, request, context):  # noqa: N802 - ім'я з контракту
        with self.app.app_context():
            check = validate_token(request.token)
            if not check.is_valid:
                return auth_pb2.ValidateTokenResponse(
                    is_valid=False, message=check.message
                )
            return auth_pb2.ValidateTokenResponse(
                is_valid=True, user_id=str(check.user.id), roles=[check.user.role]
            )


class UserServicer(auth_pb2_grpc.UserServiceServicer):
    def __init__(self, app):
        self.app = app

    def ValidateUser(self, request, context):  # noqa: N802
        return self.find_user(request.user_id)

    def GetUser(self, request, context):  # noqa: N802
        return self.find_user(request.user_id)

    def find_user(self, user_id):
        """Користувач, якщо він існує і доступний автору виклику.

        Чужий користувач для звичайного користувача виглядає як неіснуючий.
        """
        missing = auth_pb2.UserResponse(exists=False, user_id=user_id)
        if not 1 <= user_id <= MAX_ID or not can_access(current_caller(), user_id):
            return missing
        with self.app.app_context():
            user = db.session.get(User, user_id)
            if user is None:
                return missing
            return auth_pb2.UserResponse(exists=True, user_id=user.id, role=user.role)


def make_authenticator(app):
    """Перевірка токена для перехоплювача: Caller або причина відмови."""

    def authenticate(token):
        with app.app_context():
            check = validate_token(token)
            if not check.is_valid:
                return None, check.message
            return Caller(check.user.id, frozenset([check.user.role])), ""

    return authenticate


def create_grpc_server(app, address=None):
    """gRPC-сервер з обома сервісами і перехоплювачем RBAC.

    Повертає (сервер, порт); порт 0 в адресі означає будь-який вільний (тести).
    Сервер треба запустити методом start().
    """
    address = address or f"[::]:{app.config['GRPC_PORT']}"
    server = grpc.server(
        futures.ThreadPoolExecutor(
            max_workers=app.config["GRPC_MAX_WORKERS"],
            thread_name_prefix="grpc",
        ),
        interceptors=[RBACServerInterceptor(METHOD_ROLES, make_authenticator(app))],
    )
    auth_pb2_grpc.add_AuthServiceServicer_to_server(AuthServicer(app), server)
    auth_pb2_grpc.add_UserServiceServicer_to_server(UserServicer(app), server)
    port = server.add_insecure_port(address)
    return server, port
