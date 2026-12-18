"""Користувачі. Створюються через POST /register (app/auth.py)."""

from flask import Blueprint, abort, jsonify
from sqlalchemy import delete, select

from app.models import Role, User, db
from app.schemas import RoleSchema, UserSchema
from app.security import authenticated, can_access_user, roles_required
from app.validation import load_body

bp = Blueprint("users", __name__)


def abort_not_found(user_id):
    abort(404, description=f"User with id {user_id} not found")


@bp.get("/users")
@roles_required(Role.AUDITOR, Role.ADMIN)
def list_users():
    users = db.session.scalars(select(User).order_by(User.id))
    return jsonify(UserSchema(many=True).dump(users))


@bp.get("/user/<id:user_id>")
@authenticated
def get_user(user_id):
    # Чужий профіль для звичайного користувача виглядає як неіснуючий
    user = db.session.get(User, user_id) if can_access_user(user_id) else None
    if user is None:
        abort_not_found(user_id)
    return jsonify(UserSchema().dump(user))


@bp.delete("/user/<id:user_id>")
@roles_required(Role.ADMIN)
def delete_user(user_id):
    # Дані користувача в Expense Service (рахунок, записи, персональні
    # категорії) залишаються, але стають недоступними: Expense Service
    # перевіряє кожного користувача через gRPC, а id не перевикористовуються
    result = db.session.execute(delete(User).where(User.id == user_id))
    db.session.commit()
    if result.rowcount == 0:
        abort_not_found(user_id)
    return "", 204


@bp.patch("/user/<id:user_id>/role")
@roles_required(Role.ADMIN)
def change_role(user_id):
    """Зміна ролі. Наявні токени користувача після цього перестають діяти."""
    change = load_body(RoleSchema())
    user = db.session.get(User, user_id)
    if user is None:
        abort_not_found(user_id)
    user.role = change.role
    db.session.commit()
    return jsonify(UserSchema().dump(user))
