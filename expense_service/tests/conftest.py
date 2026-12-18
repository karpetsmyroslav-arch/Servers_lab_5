"""Фікстури Expense Service.

User Service у тестах замінює FakeUserService - справжній gRPC-сервер на
вільному порту з тим самим контрактом (proto/auth.proto) і тими самими
правилами доступу. Тож тести проходять через gRPC-клієнт, клієнтський
перехоплювач і HTTP/2 так само, як у Docker Compose, але без БД користувачів.
Сам User Service і його RBAC-перехоплювач перевіряють тести user_service/.
"""

import threading
from concurrent import futures

import grpc
import pytest
from auth_grpc import auth_pb2, auth_pb2_grpc
from flask_migrate import downgrade, upgrade
from sqlalchemy import create_engine, text

from app import create_app
from app.config import database_url, make_config
from app.models import db

# Окрема БД, щоб тести не чіпали дані локальної розробки
TEST_DATABASE = database_url().database + "_test"

READ_ALL_ROLES = {"auditor", "admin"}
WRITE_ROLES = {"user", "admin"}


class FakeUserService(
    auth_pb2_grpc.AuthServiceServicer, auth_pb2_grpc.UserServiceServicer
):
    """Користувачі в пам'яті: id -> роль, токен -> id.

    Повторює поведінку User Service: недійсний токен у ValidateToken -
    is_valid=false; ValidateUser і GetUser вимагають токен у metadata
    (UNAUTHENTICATED) і ролі (PERMISSION_DENIED); чужий користувач для
    звичайного користувача не існує. Запам'ятовує кожен виклик з metadata.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.roles = {}
            self.tokens = {}
            self.calls = []
            self.next_id = 1

    def add_user(self, role):
        with self.lock:
            user_id = self.next_id
            self.next_id += 1
            self.roles[user_id] = role
            token = f"token-{user_id}-{role}"
            self.tokens[token] = user_id
            return user_id, token

    def delete_user(self, user_id):
        with self.lock:
            self.roles.pop(user_id, None)

    def calls_to(self, method):
        return [call for call in self.calls if call[0] == method]

    def _record(self, method, request, context):
        metadata = dict(context.invocation_metadata())
        with self.lock:
            self.calls.append((method, request, metadata))
        return metadata

    def _caller(self, token):
        user_id = self.tokens.get(token)
        role = self.roles.get(user_id)
        return (user_id, role) if role else (None, None)

    def ValidateToken(self, request, context):  # noqa: N802 - ім'я з контракту
        self._record("ValidateToken", request, context)
        user_id, role = self._caller(request.token)
        if user_id is None:
            return auth_pb2.ValidateTokenResponse(
                is_valid=False, message="Invalid access token: fake"
            )
        return auth_pb2.ValidateTokenResponse(
            is_valid=True, user_id=str(user_id), roles=[role]
        )

    def _lookup(self, method, request, context, required_roles):
        metadata = self._record(method, request, context)
        scheme, _, token = metadata.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            context.abort(grpc.StatusCode.UNAUTHENTICATED, "Missing token")
        caller_id, caller_role = self._caller(token)
        if caller_id is None:
            context.abort(grpc.StatusCode.UNAUTHENTICATED, "Invalid access token")
        if caller_role not in required_roles:
            context.abort(grpc.StatusCode.PERMISSION_DENIED, "Access denied")
        user_id = request.user_id
        visible = caller_role in READ_ALL_ROLES or caller_id == user_id
        if not visible or user_id not in self.roles:
            return auth_pb2.UserResponse(exists=False, user_id=user_id)
        return auth_pb2.UserResponse(
            exists=True, user_id=user_id, role=self.roles[user_id]
        )

    def ValidateUser(self, request, context):  # noqa: N802
        return self._lookup("ValidateUser", request, context, WRITE_ROLES)

    def GetUser(self, request, context):  # noqa: N802
        return self._lookup("GetUser", request, context, WRITE_ROLES | {"auditor"})


@pytest.fixture(scope="session")
def fake_user_service():
    service = FakeUserService()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=16))
    auth_pb2_grpc.add_AuthServiceServicer_to_server(service, server)
    auth_pb2_grpc.add_UserServiceServicer_to_server(service, server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    service.target = f"127.0.0.1:{port}"
    yield service
    server.stop(None)


def make_test_config(user_service_target):
    return make_config(TEST_DATABASE) | {
        "USER_SERVICE_GRPC_TARGET": user_service_target
    }


def ensure_test_database():
    engine = create_engine(database_url("postgres"), isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        exists = connection.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": TEST_DATABASE},
        )
        if not exists:
            connection.execute(text(f'CREATE DATABASE "{TEST_DATABASE}"'))
    engine.dispose()


@pytest.fixture(scope="session")
def app(fake_user_service):
    """Застосунок із тестовою БД, схему якої створюють міграції.

    Міграції проганяються вниз до нуля і знову вгору, тож downgrade теж
    перевіряється при кожному запуску тестів.
    """
    ensure_test_database()
    app = create_app(make_test_config(fake_user_service.target))
    with app.app_context():
        upgrade()
        downgrade(revision="base")
        upgrade()
    yield app
    with app.app_context():
        db.engine.dispose()


@pytest.fixture
def clean_db(app, fake_user_service):
    """Порожня БД і порожній User Service; лічильники id починаються з 1."""
    fake_user_service.reset()
    with app.app_context():
        db.session.execute(
            text("TRUNCATE categories, accounts, records RESTART IDENTITY CASCADE")
        )
        db.session.commit()


@pytest.fixture
def client(app, clean_db):
    """Анонімний клієнт (без токена) до застосунку з порожньою БД."""
    return app.test_client()


def authorized_client(app, token):
    """Клієнт, що додає Authorization: Bearer <token> до кожного запиту."""
    authorized = app.test_client()
    authorized.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {token}"
    return authorized


@pytest.fixture
def make_user(app, clean_db, fake_user_service):
    """Фабрика: реєструє користувача з роллю в User Service і повертає клієнт.

    id видаються по черзі з 1, як у БД User Service. У клієнта є атрибути
    user_id та token.
    """

    def make_user(_username, role="user"):
        user_id, token = fake_user_service.add_user(str(role))
        authorized = authorized_client(app, token)
        authorized.user_id = user_id
        authorized.token = token
        return authorized

    return make_user


@pytest.fixture
def user(make_user):
    return make_user("anna")


@pytest.fixture
def auditor(make_user):
    return make_user("auditor", "auditor")


@pytest.fixture
def admin(make_user):
    return make_user("admin", "admin")


@pytest.fixture
def user_jwt_header(user):
    """Заголовок авторизації звичайного користувача."""
    return {"Authorization": f"Bearer {user.token}"}
