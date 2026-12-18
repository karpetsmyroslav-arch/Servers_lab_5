from flask import request


def load_body(schema):
    """Тіло запиту, перевірене схемою, як DTO.

    Некоректний JSON дає 400 від Flask, а помилки схеми (ValidationError)
    перетворюються на 400 обробником у app.errors.
    """
    # force: некоректний Content-Type не має значення, якщо тіло є валідним JSON
    return schema.load(request.get_json(force=True))


def load_query(schema):
    """Query-параметри, перевірені схемою, як DTO."""
    return schema.load(request.args)
