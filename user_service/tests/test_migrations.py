from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from app import create_app
from app.models import db
from tests.conftest import PASSWORD, make_test_config


def test_migrations_match_models(app):
    """Схема після міграцій збігається з моделями ORM: нової міграції не треба."""
    with app.app_context(), db.engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), db.metadata)

    assert diff == []


def test_database_holds_only_users(app):
    """БД User Service ізольована: таблиць Expense Service у ній немає."""
    with app.app_context():
        tables = set(inspect(db.engine).get_table_names())

    assert tables == {"alembic_version", "users"}


def test_data_survives_app_restart(app, client):
    """Дані зберігаються в БД, а не в пам'яті процесу."""
    credentials = {"username": "anna", "password": PASSWORD}
    client.post("/register", json=credentials)

    restarted = create_app(make_test_config()).test_client()

    assert restarted.post("/login", json=credentials).status_code == 200
