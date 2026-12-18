"""Публічні ендпоінти реєстрації та входу."""

from flask import Blueprint, current_app, jsonify, url_for
from flask_jwt_extended import create_access_token
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.errors import ApiError, error_response
from app.models import Role, User, db
from app.schemas import LoginSchema, RegisterSchema, TokenSchema, UserSchema
from app.security import (
    access_token_claims,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.validation import load_body

bp = Blueprint("auth", __name__)


def username_taken(username):
    return ApiError(409, "conflict", f"Username '{username}' is already taken")


def find_user(username):
    return db.session.scalar(select(User).where(User.username == username))


@bp.post("/register")
def register():
    """Реєстрація. Роль завжди user.

    Рахунок створює Expense Service при першому зверненні до нього.
    """
    registration = load_body(RegisterSchema())
    if find_user(registration.username) is not None:
        raise username_taken(registration.username)

    user = User(
        username=registration.username,
        name=registration.name,
        password_hash=hash_password(registration.password),
        role=Role.USER,
    )
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        # Паралельна реєстрація з тим самим логіном (UNIQUE у БД)
        db.session.rollback()
        raise username_taken(registration.username) from None

    location = url_for("users.get_user", user_id=user.id)
    return jsonify(UserSchema().dump(user)), 201, {"Location": location}


@bp.post("/login")
def login():
    """Перевірка логіна й пароля та видача Access JWT з роллю в claims."""
    credentials = load_body(LoginSchema())
    user = find_user(credentials.username)

    if user is None:
        # Хешуємо пароль і для неіснуючого логіна, щоб час відповіді
        # не підказував, які логіни зареєстровані
        hash_password(credentials.password)
        valid = False
    else:
        valid = verify_password(credentials.password, user.password_hash)
    if not valid:
        return error_response(
            401, "invalid_credentials", "Invalid username or password"
        )

    if needs_rehash(user.password_hash):
        # Параметри Argon2 посилили: оновлюємо хеш, поки маємо пароль
        user.password_hash = hash_password(credentials.password)
        db.session.commit()

    token = create_access_token(
        identity=str(user.id), additional_claims=access_token_claims(user)
    )
    expires_in = current_app.config["JWT_ACCESS_TOKEN_EXPIRES"].total_seconds()
    body = {"access_token": token, "expires_in": int(expires_in)}
    return jsonify(TokenSchema().dump(body))
