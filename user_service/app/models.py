from enum import StrEnum

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint, MetaData, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAME_LENGTH = 100
USERNAME_LENGTH = 50


class Base(DeclarativeBase):
    # Сталі імена обмежень, щоб міграції могли посилатися на них
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


db = SQLAlchemy(model_class=Base)


class Role(StrEnum):
    """Ролі користувачів для RBAC."""

    USER = "user"
    AUDITOR = "auditor"
    ADMIN = "admin"


ROLE_CHECK = "role IN ({})".format(", ".join(f"'{role}'" for role in Role))


class User(db.Model):
    """Користувач. Рахунки, категорії та витрати живуть в Expense Service."""

    __tablename__ = "users"
    __table_args__ = (CheckConstraint(ROLE_CHECK, name="role_valid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # Логін для входу: унікальний, зберігається в нижньому регістрі
    username: Mapped[str] = mapped_column(String(USERNAME_LENGTH), unique=True)
    name: Mapped[str] = mapped_column(String(NAME_LENGTH))
    # Лише Argon2id-хеш; сам пароль ніде не зберігається
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(
        String(16), default=Role.USER, server_default=Role.USER
    )
