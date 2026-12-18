"""Схеми marshmallow: перевірка вхідних даних і серіалізація відповідей.

Вхідні схеми після перевірки повертають не словник, а незмінний DTO
(dataclass). Далі по застосунку передаються лише перевірені DTO.
"""

from dataclasses import dataclass
from decimal import Decimal

from marshmallow import (
    EXCLUDE,
    RAISE,
    Schema,
    ValidationError,
    fields,
    post_load,
    validate,
)

from app.models import NAME_LENGTH

MAX_ID = 2**31 - 1  # межа типу INTEGER у PostgreSQL
MAX_AMOUNT = Decimal("1000000000")
CENT = Decimal("0.01")
FILTER_REQUIRED_MESSAGE = (
    "At least one query parameter ('user_id' or 'category_id') "
    "is required for filtration"
)


# --- DTO ---------------------------------------------------------------------


@dataclass(frozen=True)
class NewName:
    name: str


@dataclass(frozen=True)
class NewRecord:
    user_id: int | None  # None - запис для самого автора запиту
    category_id: int
    amount: Decimal


@dataclass(frozen=True)
class Deposit:
    amount: Decimal


@dataclass(frozen=True)
class RecordFilter:
    user_id: int | None
    category_id: int | None


# --- Поля --------------------------------------------------------------------


class TrimmedString(fields.String):
    """Рядок без пробілів по краях."""

    def _deserialize(self, value, attr, data, **kwargs):
        return super()._deserialize(value, attr, data, **kwargs).strip()


class Amount(fields.Decimal):
    """Грошова сума: від 0.01 до MAX_AMOUNT, не більше двох знаків після коми.

    Приймається числом або рядком. Округлення не відбувається: 1.999 - помилка.
    """

    def __init__(self, **kwargs):
        super().__init__(allow_nan=False, as_string=True, **kwargs)

    def _deserialize(self, value, attr, data, **kwargs):
        amount = super()._deserialize(value, attr, data, **kwargs)
        if not CENT <= amount <= MAX_AMOUNT:
            raise ValidationError(f"Must be between {CENT} and {MAX_AMOUNT}.")
        if amount != amount.quantize(CENT):
            raise ValidationError("Must have at most 2 decimal places.")
        return amount.quantize(CENT)


def Id(**kwargs):  # noqa: N802 - фабрика поля, використовується як клас
    """Ідентифікатор: додатне ціле, що вміщується в INTEGER."""
    return fields.Integer(validate=validate.Range(min=1, max=MAX_ID), **kwargs)


def Name(**kwargs):  # noqa: N802
    kwargs.setdefault("required", True)
    return TrimmedString(validate=validate.Length(min=1, max=NAME_LENGTH), **kwargs)


# --- Вхідні схеми ------------------------------------------------------------


class NameSchema(Schema):
    """Тіло POST /category і POST /category/global."""

    name = Name()

    @post_load
    def to_dto(self, data, **kwargs):
        return NewName(**data)


class NewRecordSchema(Schema):
    """Тіло POST /record. strict: рядок "1" не приймається як id.

    Без user_id запис створюється для автора запиту.
    """

    user_id = Id(load_default=None, allow_none=False, strict=True)
    category_id = Id(required=True, strict=True)
    amount = Amount(required=True)

    @post_load
    def to_dto(self, data, **kwargs):
        return NewRecord(**data)


class DepositSchema(Schema):
    """Тіло POST /user/<id>/account/deposit."""

    amount = Amount(required=True)

    @post_load
    def to_dto(self, data, **kwargs):
        return Deposit(**data)


class RecordFilterSchema(Schema):
    """Query-параметри GET /record. Невідомі параметри ігноруються.

    Звичайному користувачу user_id підставляється з токена, тому вимога
    хоча б одного параметра діє лише для аудитора та адміна (records.py).
    """

    class Meta:
        unknown = EXCLUDE

    user_id = Id(load_default=None)
    category_id = Id(load_default=None)

    @post_load
    def to_dto(self, data, **kwargs):
        return RecordFilter(**data)


# --- Параметри методів JSON-RPC ----------------------------------------------


class IdParamsSchema(Schema):
    """params методів get_record, delete_record, delete_category."""

    id = Id(required=True, strict=True)


class UserIdParamsSchema(Schema):
    """params методу get_account."""

    user_id = Id(required=True, strict=True)


class DepositParamsSchema(Schema):
    """params методу deposit: користувач і сума."""

    user_id = Id(required=True, strict=True)
    amount = Amount(required=True)


class NoParamsSchema(Schema):
    """Метод без параметрів: будь-яке поле - помилка."""


class StrictRecordFilterSchema(RecordFilterSchema):
    """params методу find_records: на відміну від query-рядка, невідомі
    параметри відхиляються, а id мають бути числами, а не рядками."""

    class Meta:
        unknown = RAISE

    user_id = Id(load_default=None, strict=True)
    category_id = Id(load_default=None, strict=True)


# --- Вихідні схеми -----------------------------------------------------------


class CategorySchema(Schema):
    id = fields.Integer()
    name = fields.String()
    # null - глобальна категорія, інакше id власника персональної
    owner_id = fields.Integer(allow_none=True)


class AccountSchema(Schema):
    # Суми віддаються рядком, щоб клієнт не втратив точність на float
    id = fields.Integer()
    user_id = fields.Integer()
    balance = fields.Decimal(as_string=True)


class RecordSchema(Schema):
    id = fields.Integer()
    user_id = fields.Integer()
    category_id = fields.Integer()
    created_at = fields.DateTime(format="iso")
    amount = fields.Decimal(as_string=True)
