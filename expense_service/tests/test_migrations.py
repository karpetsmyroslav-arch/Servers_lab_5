from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from app.models import db


def test_migrations_match_models(app):
    """Схема після міграцій збігається з моделями ORM: нової міграції не треба."""
    with app.app_context(), db.engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), db.metadata)

    assert diff == []


def test_database_has_no_users_table(app):
    """БД Expense Service ізольована: користувачі лише в БД User Service."""
    with app.app_context():
        inspector = inspect(db.engine)
        tables = set(inspector.get_table_names())
        foreign_keys = {
            (table, key["referred_table"])
            for table in tables
            for key in inspector.get_foreign_keys(table)
        }

    assert tables == {"alembic_version", "categories", "accounts", "records"}
    # Єдиний зовнішній ключ - всередині сервісу; на користувачів посилань немає
    assert foreign_keys == {("records", "categories")}
