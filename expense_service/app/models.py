"""Моделі Expense Service: категорії, рахунки та записи витрат.

Користувачі живуть в іншій БД (User Service), тому user_id і owner_id -
звичайні числа без зовнішнього ключа. Існування користувача перевіряється
gRPC-викликом до User Service (app/user_client.py).
"""

from datetime import datetime
from decimal import Decimal

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    MetaData,
    Numeric,
    String,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAME_LENGTH = 100
# Суми зберігаються як NUMERIC: копійки не губляться, як це буває з float
AMOUNT_TYPE = Numeric(12, 2)
BALANCE_TYPE = Numeric(14, 2)
MAX_BALANCE = Decimal("999999999999.99")  # найбільше значення NUMERIC(14, 2)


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


class Category(db.Model):
    """Категорія витрат: глобальна (owner_id = NULL) або персональна."""

    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(NAME_LENGTH))
    # id користувача з User Service
    owner_id: Mapped[int | None] = mapped_column(index=True)

    records: Mapped[list["Record"]] = relationship(
        back_populates="category", cascade="all, delete-orphan", passive_deletes=True
    )


class Account(db.Model):
    """Рахунок користувача. Створюється при першому зверненні, один на користувача."""

    __tablename__ = "accounts"
    __table_args__ = (CheckConstraint("balance >= 0", name="balance_not_negative"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(unique=True)
    balance: Mapped[Decimal] = mapped_column(
        BALANCE_TYPE, default=Decimal("0.00"), server_default="0"
    )


class Record(db.Model):
    __tablename__ = "records"
    __table_args__ = (CheckConstraint("amount > 0", name="amount_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(index=True)
    category_id: Mapped[int] = mapped_column(
        ForeignKey("categories.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    amount: Mapped[Decimal] = mapped_column(AMOUNT_TYPE)

    category: Mapped[Category] = relationship(back_populates="records")
