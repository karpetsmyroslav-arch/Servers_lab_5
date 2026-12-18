"""Аутентифікація та ролі в Expense Service.

Токен з заголовка "Authorization: Bearer <token>" перевіряє User Service
(gRPC AuthService.ValidateToken). Результат кешується на час HTTP-запиту,
тож пакетний JSON-RPC запит перевіряє токен один раз на всі виклики.
"""

from dataclasses import dataclass

from flask import g, request

from app.user_client import forbidden, unauthorized, user_service

USER, AUDITOR, ADMIN = "user", "auditor", "admin"
ALL_ROLES = frozenset({USER, AUDITOR, ADMIN})
# Ролі, яким видно дані всіх користувачів
READ_ALL_ROLES = frozenset({AUDITOR, ADMIN})
# Ролі, яким дозволено змінювати дані (аудитор лише читає)
WRITE_ROLES = frozenset({USER, ADMIN})

BEARER_HINT = "Expected 'Authorization: Bearer <JWT>'"


@dataclass(frozen=True)
class Caller:
    """Автор запиту за даними User Service."""

    id: int
    roles: frozenset[str]

    def has_role(self, *roles):
        return bool(self.roles & set(roles))

    def can_read_all(self):
        return self.has_role(*READ_ALL_ROLES)

    def can_access_user(self, user_id):
        """Звичайний користувач бачить лише себе; аудитор та адмін - усіх."""
        return self.can_read_all() or self.id == user_id


def bearer_token():
    header = request.headers.get("Authorization")
    if not header:
        raise unauthorized("Missing Authorization Header", "unauthorized")
    scheme, _, token = header.strip().partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise unauthorized(f"Bad Authorization header. {BEARER_HINT}", "unauthorized")
    return token.strip()


def authenticate() -> Caller:
    token = bearer_token()
    # Для клієнтського gRPC-перехоплювача: він передає токен у metadata
    g.access_token = token
    info = user_service().validate_token(token)
    if not info.is_valid:
        raise unauthorized(info.message or "Invalid access token")
    return Caller(info.user_id, info.roles)


def current_caller() -> Caller:
    """Автор запиту; перевірка через gRPC - раз на HTTP-запит.

    Помилка теж запам'ятовується: у пакеті JSON-RPC кожен виклик отримає
    ту саму відповідь без повторних звернень до User Service.
    """
    if "caller" not in g:
        try:
            g.caller = authenticate()
        except Exception as error:
            g.caller = error
    if isinstance(g.caller, Exception):
        raise g.caller
    return g.caller


def require_roles(*roles) -> Caller:
    """Автор запиту, якщо в нього є хоча б одна з ролей.

    Без дійсного токена - 401, без потрібної ролі - 403.
    """
    caller = current_caller()
    if not caller.has_role(*roles):
        raise forbidden()
    return caller
