from flask import jsonify
from marshmallow import ValidationError
from werkzeug.exceptions import HTTPException

ERROR_CODES = {400: "invalid_request"}


class ApiError(Exception):
    """Помилка бізнес-логіки з власним кодом, наприклад insufficient_funds."""

    def __init__(self, status, error, message):
        super().__init__(message)
        self.status = status
        self.error = error
        self.message = message


def error_response(status, error, message, **extra):
    response = jsonify({"error": error, "message": message, **extra})
    response.status_code = status
    return response


def handle_http_exception(error):
    """Єдиний JSON-формат для всіх HTTP-помилок замість HTML-сторінок Flask."""
    code = ERROR_CODES.get(error.code, error.name.lower().replace(" ", "_"))
    response = error_response(error.code, code, error.description)

    # Зберігаємо службові заголовки, наприклад Allow для 405
    for name, value in error.get_headers():
        if name.lower() != "content-type":
            response.headers[name] = value
    return response


def handle_validation_error(error):
    """400 з описом помилок для кожного поля.

    Помилки, що не стосуються окремого поля, лежать під ключем "_schema".
    """
    return error_response(
        400,
        "invalid_request",
        "Request validation failed",
        errors=error.normalized_messages(),
    )


def handle_api_error(error):
    return error_response(error.status, error.error, error.message)


def register_error_handlers(app):
    app.register_error_handler(HTTPException, handle_http_exception)
    app.register_error_handler(ValidationError, handle_validation_error)
    app.register_error_handler(ApiError, handle_api_error)
