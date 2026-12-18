"""Команди flask users ... для керування користувачами з консолі.

Через API роль admin видати нікому не можна, поки немає жодного адміна,
тому першого адміністратора створюють цією командою:

    flask users create admin --role admin
"""

import click
from flask.cli import AppGroup
from marshmallow import ValidationError
from sqlalchemy import select

from app.models import Role, User, db
from app.schemas import RegisterSchema
from app.security import hash_password

users_cli = AppGroup("users", help="Керування користувачами.")
ROLE_CHOICE = click.Choice([role.value for role in Role])


def find_user(username):
    user = db.session.scalar(select(User).where(User.username == username.lower()))
    if user is None:
        raise click.ClickException(f"User '{username}' not found")
    return user


@users_cli.command("create")
@click.argument("username")
@click.option("--role", type=ROLE_CHOICE, default=Role.USER.value, show_default=True)
@click.option("--name", help="Ім'я для відображення (за замовчуванням логін).")
@click.password_option(
    envvar="NEW_USER_PASSWORD", help="Пароль (або змінна NEW_USER_PASSWORD)."
)
def create_user(username, role, name, password):
    """Створити користувача з будь-якою роллю."""
    body = {"username": username, "password": password}
    if name is not None:
        body["name"] = name
    try:
        registration = RegisterSchema().load(body)
    except ValidationError as error:
        raise click.ClickException(str(error.normalized_messages())) from None
    if db.session.scalar(select(User).where(User.username == registration.username)):
        raise click.ClickException(f"User '{registration.username}' already exists")

    user = User(
        username=registration.username,
        name=registration.name,
        password_hash=hash_password(registration.password),
        role=role,
    )
    db.session.add(user)
    db.session.commit()
    click.echo(f"Created user '{user.username}' (id {user.id}) with role {role}")


@users_cli.command("set-role")
@click.argument("username")
@click.argument("role", type=ROLE_CHOICE)
def set_role(username, role):
    """Змінити роль користувача."""
    user = find_user(username)
    user.role = role
    db.session.commit()
    click.echo(f"User '{user.username}' now has role {role}")
