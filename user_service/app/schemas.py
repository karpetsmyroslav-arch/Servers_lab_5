"""Схеми marshmallow: перевірка вхідних даних і серіалізація відповідей.

Вхідні схеми після перевірки повертають не словник, а незмінний DTO
(dataclass). Далі по застосунку передаються лише перевірені DTO.
"""

from dataclasses import dataclass

from marshmallow import Schema, fields, post_load, validate

from app.models import NAME_LENGTH, USERNAME_LENGTH, Role

MAX_ID = 2**31 - 1  # межа типу INTEGER у PostgreSQL
USERNAME_MIN_LENGTH = 3
USERNAME_PATTERN = r"^[a-z0-9_.-]+$"
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
# --- DTO ---------------------------------------------------------------------


@dataclass(frozen=True)
class Registration:
    username: str
    password: str
    name: str


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str


@dataclass(frozen=True)
class RoleChange:
    role: Role


# --- Поля --------------------------------------------------------------------


class TrimmedString(fields.String):
    """Рядок без пробілів по краях."""

    def _deserialize(self, value, attr, data, **kwargs):
        return super()._deserialize(value, attr, data, **kwargs).strip()


class Username(TrimmedString):
    """Логін без урахування регістру: зберігається в нижньому регістрі."""

    def _deserialize(self, value, attr, data, **kwargs):
        return super()._deserialize(value, attr, data, **kwargs).lower()


def Name(**kwargs):  # noqa: N802
    kwargs.setdefault("required", True)
    return TrimmedString(validate=validate.Length(min=1, max=NAME_LENGTH), **kwargs)


# --- Вхідні схеми ------------------------------------------------------------


class RegisterSchema(Schema):
    """Тіло POST /register. Поле role не приймається: роль завжди user."""

    username = Username(
        required=True,
        validate=[
            validate.Length(min=USERNAME_MIN_LENGTH, max=USERNAME_LENGTH),
            validate.Regexp(
                USERNAME_PATTERN,
                error="Only latin letters, digits and '_', '.', '-' are allowed.",
            ),
        ],
    )
    # Пароль не обрізається: пробіли по краях - теж його символи
    password = fields.String(
        required=True,
        validate=validate.Length(min=PASSWORD_MIN_LENGTH, max=PASSWORD_MAX_LENGTH),
    )
    name = Name(required=False)

    @post_load
    def to_dto(self, data, **kwargs):
        # Ім'я не обов'язкове: без нього користувача видно під логіном
        return Registration(
            username=data["username"],
            password=data["password"],
            name=data.get("name", data["username"]),
        )


class LoginSchema(Schema):
    """Тіло POST /login. Правила довжини тут не перевіряються, лише тип."""

    username = Username(required=True)
    password = fields.String(required=True)

    @post_load
    def to_dto(self, data, **kwargs):
        return Credentials(**data)


class RoleSchema(Schema):
    """Тіло PATCH /user/<id>/role."""

    role = fields.Enum(Role, by_value=True, required=True)

    @post_load
    def to_dto(self, data, **kwargs):
        return RoleChange(**data)


# --- Вихідні схеми -----------------------------------------------------------


class UserSchema(Schema):
    # password_hash ніколи не потрапляє у відповіді
    id = fields.Integer()
    username = fields.String()
    name = fields.String()
    role = fields.String()


class TokenSchema(Schema):
    access_token = fields.String()
    token_type = fields.Constant("Bearer")
    expires_in = fields.Integer()
