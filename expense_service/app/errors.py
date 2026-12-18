"""Помилки API: єдиний JSON-формат для REST і опис для JSON-RPC.

Бізнес-логіка (app/services.py) не знає, через який протокол її викликали:
вона кидає ApiError, HTTPException (abort) або ValidationError. REST
перетворює їх на HTTP-відповідь тут, JSON-RPC - на об'єкт error (app/jsonrpc.py).
Обидва беруть статус, код і повідомлення з describe().
"""

from dataclasses import dataclass, field

from flask import jsonify
from marshmallow import ValidationError
from werkzeug.exceptions import HTTPException

ERROR_CODES = {400: "invalid_request"}


class ApiError(Exception):
    """Помилка бізнес-логіки з власним кодом, наприклад insufficient_funds."""

    def __init__(self, status, error, message, headers=None):
        super().__init__(message)
        self.status = status
        self.error = error
        self.message = message
        self.headers = headers or {}


@dataclass(frozen=True)
class ErrorInfo:
    status: int
    error: str
    message: str
    extra: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)


def describe(exception) -> ErrorInfo | None:
    """Статус, код і повідомлення для відомої помилки; None - для невідомої."""
    if isinstance(exception, ApiError):
        return ErrorInfo(
            exception.status,
            exception.error,
            exception.message,
            headers=exception.headers,
        )
    if isinstance(exception, ValidationError):
        # Помилки, що не стосуються окремого поля, лежать під ключем "_schema"
        return ErrorInfo(
            400,
            "invalid_request",
            "Request validation failed",
            extra={"errors": exception.normalized_messages()},
        )
    if isinstance(exception, HTTPException):
        code = ERROR_CODES.get(exception.code, exception.name.lower().replace(" ", "_"))
        # Зберігаємо службові заголовки, наприклад Allow для 405
        headers = {
            name: value
            for name, value in exception.get_headers()
            if name.lower() != "content-type"
        }
        return ErrorInfo(exception.code, code, exception.description, headers=headers)
    return None


def error_response(status, error, message, **extra):
    response = jsonify({"error": error, "message": message, **extra})
    response.status_code = status
    return response


def handle_known_error(exception):
    info = describe(exception)
    response = error_response(info.status, info.error, info.message, **info.extra)
    response.headers.update(info.headers)
    return response


def register_error_handlers(app):
    for exception_type in (HTTPException, ValidationError, ApiError):
        app.register_error_handler(exception_type, handle_known_error)
