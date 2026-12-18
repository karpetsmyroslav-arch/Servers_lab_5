"""Безпека: хешування паролів (Argon2id), JWT та рольова модель доступу (RBAC)."""

from dataclasses import dataclass
from functools import wraps

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError
from flask import current_app
from flask_jwt_extended import (
    JWTManager,
    current_user,
    decode_token,
    get_jwt,
    jwt_required,
)
from flask_jwt_extended.exceptions import JWTExtendedException
from jwt.exceptions import ExpiredSignatureError, InvalidTokenError

from app.errors import error_response
from app.models import Role, User, db

MIN_SECRET_LENGTH = 32  # HS256: ключ не коротший за розмір хешу (RFC 7518, 3.2)

ALL_ROLES = tuple(Role)
# Ролі, яким видно дані всіх користувачів
READ_ALL_ROLES = (Role.AUDITOR, Role.ADMIN)
# Ролі, яким дозволено змінювати дані (аудитор лише читає)
WRITE_ROLES = (Role.USER, Role.ADMIN)

jwt = JWTManager()


# --- Паролі ------------------------------------------------------------------


def make_password_hasher(config):
    """Argon2id з параметрами з конфігурації (за замовчуванням RFC 9106)."""
    return PasswordHasher(
        time_cost=config["ARGON2_TIME_COST"],
        memory_cost=config["ARGON2_MEMORY_COST"],
        parallelism=config["ARGON2_PARALLELISM"],
        type=Type.ID,
    )


def password_hasher() -> PasswordHasher:
    return current_app.extensions["password_hasher"]


def hash_password(password: str) -> str:
    """Стійкий Argon2id-хеш пароля з випадковою сіллю."""
    return password_hasher().hash(password)


def verify_password(password: str, hashed: str) -> bool:
    """Чи відповідає пароль хешу. Пошкоджений або чужий хеш - просто False."""
    try:
        return password_hasher().verify(hashed, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(hashed: str) -> bool:
    """Чи створено хеш зі слабшими параметрами, ніж поточні."""
    return password_hasher().check_needs_rehash(hashed)


# --- Ролі --------------------------------------------------------------------


def forbidden():
    return error_response(403, "forbidden", "Access denied: insufficient privileges")


def roles_required(*required_roles):
    """Декоратор перевірки ролей доступу (RBAC).

    Без дійсного токена відповідь 401, з токеном без потрібної ролі - 403.
    """

    def decorator(fn):
        @wraps(fn)
        @jwt_required()
        def wrapper(*args, **kwargs):
            user_roles = get_jwt().get("roles", [])
            if not any(role in user_roles for role in required_roles):
                return forbidden()
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def authenticated(fn):
    """Будь-який користувач з дійсним токеном."""
    return roles_required(*ALL_ROLES)(fn)


def has_role(*roles):
    return current_user.role in roles


def can_read_all():
    return has_role(*READ_ALL_ROLES)


def can_access_user(user_id):
    """Звичайний користувач бачить лише себе; аудитор та адмін - усіх."""
    return can_read_all() or current_user.id == user_id


# --- JWT ---------------------------------------------------------------------


def access_token_claims(user):
    """Claims для Access JWT: роль передається в токені."""
    return {"roles": [user.role]}


def unauthorized(error, message):
    response = error_response(401, error, message)
    response.headers["WWW-Authenticate"] = f'Bearer error="{error}"'
    return response


EXPIRED_MESSAGE = "Access token has expired"
STALE_MESSAGE = "Access token is no longer valid, please log in again"


@jwt.user_lookup_loader
def load_user(_jwt_header, jwt_data):
    """Власник токена. None (тобто 401), якщо його видалено або змінено роль.

    Токен не можна відкликати, але він перестає діяти, щойно втрачає
    відповідність користувачу: після видалення облікового запису чи зміни ролі
    треба увійти знову, тож старі привілеї не живуть до кінця строку дії.
    """
    try:
        user_id = int(jwt_data["sub"])
    except (KeyError, TypeError, ValueError):
        return None
    user = db.session.get(User, user_id)
    if user is None or jwt_data.get("roles") != [user.role]:
        return None
    return user


@jwt.unauthorized_loader
def missing_token(reason):
    return unauthorized("unauthorized", reason)


@jwt.invalid_token_loader
def invalid_token(reason):
    return unauthorized("invalid_token", f"Invalid access token: {reason}")


@jwt.expired_token_loader
def expired_token(_jwt_header, _jwt_data):
    return unauthorized("invalid_token", EXPIRED_MESSAGE)


@jwt.user_lookup_error_loader
def stale_token(_jwt_header, _jwt_data):
    return unauthorized("invalid_token", STALE_MESSAGE)


# --- Перевірка токена поза HTTP-запитом (gRPC) --------------------------------


@dataclass(frozen=True)
class TokenCheck:
    """Результат перевірки токена: власник або причина, чому токен недійсний."""

    user: User | None
    message: str = ""

    @property
    def is_valid(self):
        return self.user is not None


def validate_token(token: str) -> TokenCheck:
    """Ті самі перевірки, що й для заголовка Authorization у REST API.

    Підпис і алгоритм (лише HS256), строк дії, тип access, власник існує і
    його роль збігається з claim roles. Потрібен контекст застосунку.
    """
    if not token:
        return TokenCheck(None, "Missing access token")
    try:
        claims = decode_token(token)
    except ExpiredSignatureError:
        return TokenCheck(None, EXPIRED_MESSAGE)
    except (InvalidTokenError, JWTExtendedException) as error:
        return TokenCheck(None, f"Invalid access token: {error}")
    if claims.get("type") != "access":
        return TokenCheck(None, "Invalid access token: only access tokens are allowed")
    user = load_user(None, claims)
    if user is None:
        return TokenCheck(None, STALE_MESSAGE)
    return TokenCheck(user)


def init_security(app):
    secret = app.config.get("JWT_SECRET_KEY")
    if not secret or len(secret) < MIN_SECRET_LENGTH:
        raise RuntimeError(
            f"JWT_SECRET_KEY must be set to at least {MIN_SECRET_LENGTH} characters"
        )
    app.extensions["password_hasher"] = make_password_hasher(app.config)
    jwt.init_app(app)
