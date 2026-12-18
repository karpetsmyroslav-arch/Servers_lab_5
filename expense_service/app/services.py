"""Бізнес-логіка Expense Service, спільна для REST і JSON-RPC.

Кожна функція сама перевіряє роль автора запиту (require_roles), потім
вхідні дані (схема marshmallow), і лише тоді працює з БД. Тому обидва
протоколи мають однакові правила доступу й однакову валідацію, а аудитор
отримує 403 ще до перевірки тіла запиту.

Помилки - винятки (ApiError, abort, ValidationError): REST і JSON-RPC
перетворюють їх кожен у свій формат (app/errors.py, app/jsonrpc.py).
"""

from dataclasses import dataclass
from decimal import Decimal

from flask import abort
from marshmallow import ValidationError
from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.errors import ApiError
from app.models import MAX_BALANCE, Account, Category, Record, db
from app.schemas import (
    FILTER_REQUIRED_MESSAGE,
    DepositSchema,
    NameSchema,
    NewRecordSchema,
)
from app.security import ADMIN, ALL_ROLES, WRITE_ROLES, require_roles
from app.user_client import forbidden, user_service


def user_not_found(user_id):
    abort(404, description=f"User with id {user_id} not found")


def record_not_found(record_id):
    abort(404, description=f"Record with id {record_id} not found")


# --- Категорії ---------------------------------------------------------------


def visible_to(user_id):
    """Умова: категорія доступна користувачу - глобальна або його власна."""
    return or_(Category.owner_id.is_(None), Category.owner_id == user_id)


def list_categories():
    """Користувач бачить глобальні та свої категорії, аудитор і адмін - усі."""
    caller = require_roles(*ALL_ROLES)
    statement = select(Category).order_by(Category.id)
    if not caller.can_read_all():
        statement = statement.where(visible_to(caller.id))
    return list(db.session.scalars(statement))


def create_category(body, *, is_global=False):
    """Персональна категорія автора запиту або глобальна (лише адмін)."""
    caller = require_roles(ADMIN) if is_global else require_roles(*WRITE_ROLES)
    category = Category(
        name=NameSchema().load(body).name,
        owner_id=None if is_global else caller.id,
    )
    db.session.add(category)
    db.session.commit()
    return category


def delete_category(category_id):
    """Адмін видаляє будь-яку категорію, користувач - лише свою персональну.

    Глобальну категорію користувач бачить, тож спроба її видалити дає 403.
    Чужа персональна для нього не існує - 404. Записи категорії видаляє
    БД (ON DELETE CASCADE).
    """
    caller = require_roles(*WRITE_ROLES)
    category = db.session.get(Category, category_id)
    if not caller.has_role(ADMIN) and category is not None:
        if category.owner_id is None:
            raise forbidden()
        if category.owner_id != caller.id:
            category = None
    if category is None:
        abort(404, description=f"Category with id {category_id} not found")
    db.session.execute(delete(Category).where(Category.id == category_id))
    db.session.commit()


# --- Рахунки -----------------------------------------------------------------


def account_of(user_id, *, lock=False):
    """Рахунок користувача; створюється з нульовим балансом, якщо його ще немає.

    Користувачі реєструються в User Service, який нічого не знає про
    рахунки, тому рахунок з'являється при першому зверненні. INSERT ...
    ON CONFLICT DO NOTHING: паралельні перші звернення не створять двох
    рахунків і не впадуть на UNIQUE. lock - SELECT FOR UPDATE до кінця
    транзакції: паралельні поповнення та списання виконуються по черзі.
    """
    statement = select(Account).where(Account.user_id == user_id)
    if lock:
        statement = statement.with_for_update()
    account = db.session.scalar(statement)
    if account is None:
        db.session.execute(
            insert(Account)
            .values(user_id=user_id)
            .on_conflict_do_nothing(index_elements=[Account.user_id])
        )
        account = db.session.scalar(statement)
    return account


def ensure_visible_user(caller, user_id):
    """404, якщо користувача немає або автор запиту не може його бачити.

    Сам автор існує (його токен щойно перевірив User Service), про інших
    питаємо User Service через gRPC GetUser.
    """
    if user_id == caller.id:
        return
    if not caller.can_read_all() or not user_service().get_user(user_id).exists:
        user_not_found(user_id)


def get_account(user_id):
    """Рахунок: user - свій, аудитор і адмін - будь-якого користувача."""
    caller = require_roles(*ALL_ROLES)
    ensure_visible_user(caller, user_id)
    account = account_of(user_id)
    db.session.commit()
    return account


def deposit(user_id, body):
    """Поповнення рахунку: користувач - свого, адмін - будь-якого."""
    caller = require_roles(*WRITE_ROLES)
    if not caller.can_access_user(user_id):
        user_not_found(user_id)
    payload = DepositSchema().load(body)
    # gRPC ValidateUser: користувач існує, і автор запиту може змінювати його дані
    if not user_service().validate_user(user_id).exists:
        user_not_found(user_id)

    account = account_of(user_id, lock=True)
    if account.balance + payload.amount > MAX_BALANCE:
        raise ApiError(
            400, "balance_limit_exceeded", f"Balance cannot exceed {MAX_BALANCE}"
        )
    account.balance += payload.amount
    db.session.commit()
    return account


def debit(account, amount):
    """Списує суму з заблокованого рахунку або кидає 400 insufficient_funds."""
    if account.balance < amount:
        raise ApiError(
            400,
            "insufficient_funds",
            f"Insufficient account balance: {account.balance} available, "
            f"{amount} required",
        )
    account.balance -= amount


# --- Записи ------------------------------------------------------------------


@dataclass(frozen=True)
class CreatedRecord:
    record: Record
    remaining_balance: Decimal


def lock_category(category_id, user_id):
    """Чи існує категорія, доступна користувачу; блокує її видалення (FOR KEY SHARE).

    Це той самий замок, який БД бере при перевірці зовнішнього ключа. Узятий
    наперед, він не дає паралельному DELETE видалити категорію посеред
    створення запису і задає однаковий порядок блокувань (спершу категорія,
    потім рахунок), тож взаємних блокувань не виникає.
    """
    statement = (
        select(Category.id)
        .where(Category.id == category_id, visible_to(user_id))
        .with_for_update(read=True, key_share=True)
    )
    return db.session.scalar(statement) is not None


def create_record(body):
    """Створює витрату й списує її суму з рахунку користувача (варіант 3).

    Перед роботою з БД - синхронний gRPC-виклик UserService.ValidateUser з
    токеном автора в metadata: User Service перевіряє токен і роль (RBAC
    interceptor) та чи існує користувач. Користувач створює витрати лише
    собі (чужий виглядає як неіснуючий), адмін - будь-кому, аудитор - нікому.
    Категорія має бути глобальною або персональною категорією власника запису.
    """
    caller = require_roles(*WRITE_ROLES)
    new_record = NewRecordSchema().load(body)
    user_id = new_record.user_id or caller.id

    if not user_service().validate_user(user_id).exists:
        abort(400, description=f"User with id {user_id} does not exist")
    if not lock_category(new_record.category_id, user_id):
        abort(
            400,
            description=f"Category with id {new_record.category_id} does not exist",
        )

    account = account_of(user_id, lock=True)
    debit(account, new_record.amount)
    record = Record(
        user_id=user_id, category_id=new_record.category_id, amount=new_record.amount
    )
    db.session.add(record)
    # Списання і запис зберігаються разом або не зберігаються зовсім
    db.session.commit()
    return CreatedRecord(record, account.balance)


def accessible_record(caller, record_id):
    """Запис, якщо він існує і доступний автору запиту, інакше None.

    Чужий запис для звичайного користувача виглядає як неіснуючий (404).
    """
    record = db.session.get(Record, record_id)
    if record is None or not caller.can_access_user(record.user_id):
        return None
    return record


def get_record(record_id):
    caller = require_roles(*ALL_ROLES)
    record = accessible_record(caller, record_id)
    if record is None:
        record_not_found(record_id)
    return record


def delete_record(record_id):
    """Користувач видаляє лише свої записи, адмін - будь-які."""
    caller = require_roles(*WRITE_ROLES)
    if accessible_record(caller, record_id) is None:
        record_not_found(record_id)
    db.session.execute(delete(Record).where(Record.id == record_id))
    db.session.commit()


def find_records(load_filter):
    """Фільтрація записів.

    load_filter перевіряє параметри (query-рядок REST або params JSON-RPC) і
    повертає RecordFilter. Звичайний користувач фільтрує лише власні записи:
    user_id за замовчуванням його власний, а чужий дає 404. Аудитор та адмін
    фільтрують за всіма користувачами, але мають вказати хоча б один параметр.
    """
    caller = require_roles(*ALL_ROLES)
    record_filter = load_filter()
    user_id = record_filter.user_id
    if caller.can_read_all():
        if user_id is None and record_filter.category_id is None:
            raise ValidationError(FILTER_REQUIRED_MESSAGE)
    elif user_id is None:
        user_id = caller.id
    elif user_id != caller.id:
        user_not_found(user_id)

    statement = select(Record).order_by(Record.id)
    if user_id is not None:
        statement = statement.where(Record.user_id == user_id)
    if record_filter.category_id is not None:
        statement = statement.where(Record.category_id == record_filter.category_id)
    return list(db.session.scalars(statement))
