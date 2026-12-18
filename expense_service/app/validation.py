from flask import request


def request_body():
    """Тіло запиту як JSON без перевірки схемою (її робить app/services.py).

    Некоректний JSON дає 400 від Flask. force: Content-Type не має значення,
    якщо тіло є валідним JSON.
    """
    return request.get_json(force=True)
