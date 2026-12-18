from datetime import datetime
from decimal import Decimal

from flask.json.provider import DefaultJSONProvider


def serialize(value):
    if isinstance(value, datetime):
        return value.isoformat()
    # Decimal стає рядком, щоб клієнт не втратив точність на float
    return DefaultJSONProvider.default(value)


class ApiJSONProvider(DefaultJSONProvider):
    """JSON без втрати точності сум і з датами в ISO 8601."""

    default = staticmethod(serialize)
    ensure_ascii = False
    sort_keys = False

    def loads(self, s, **kwargs):
        kwargs.setdefault("parse_float", Decimal)
        return super().loads(s, **kwargs)
