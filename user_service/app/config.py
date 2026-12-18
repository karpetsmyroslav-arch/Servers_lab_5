import os
from datetime import timedelta

from argon2.profiles import RFC_9106_LOW_MEMORY
from sqlalchemy import URL, make_url

DEFAULT_GRPC_PORT = 50051


def database_url(database=None):
    """Адреса БД User Service: DATABASE_URL або змінні середовища POSTGRES_*.

    Значення за замовчуванням збігаються з контейнером user-db у
    docker-compose.yaml (порт 5433 на хості), тож для локальної розробки
    достатньо запустити його. database замінює назву БД (тести працюють
    з окремою БД).
    """
    if os.environ.get("DATABASE_URL"):
        url = make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql+psycopg")
    else:
        url = URL.create(
            "postgresql+psycopg",
            username=os.environ.get("POSTGRES_USER", "users"),
            password=os.environ.get("POSTGRES_PASSWORD", "users"),
            host=os.environ.get("POSTGRES_HOST", "localhost"),
            port=int(os.environ.get("POSTGRES_PORT", "5433")),
            database=os.environ.get("POSTGRES_DB", "users"),
        )
    return url.set(database=database) if database else url


def make_config(database=None):
    """Налаштування застосунку зі змінних середовища.

    JWT_SECRET_KEY не має значення за замовчуванням: без нього застосунок
    не запуститься, щоб випадково не підписувати токени відомим ключем.
    Ключ є лише в User Service: Expense Service перевіряє токени через gRPC.
    """
    expires_minutes = int(os.environ.get("JWT_ACCESS_TOKEN_EXPIRES_MINUTES", "60"))
    return {
        "JWT_SECRET_KEY": os.environ.get("JWT_SECRET_KEY"),
        "JWT_ACCESS_TOKEN_EXPIRES": timedelta(minutes=expires_minutes),
        # Токен лише в заголовку Authorization; без cookie не потрібен і CSRF-захист
        "JWT_TOKEN_LOCATION": ["headers"],
        "JWT_COOKIE_CSRF_PROTECT": False,
        # Argon2id, рекомендований профіль RFC 9106: 64 МіБ пам'яті, 3 проходи
        "ARGON2_TIME_COST": RFC_9106_LOW_MEMORY.time_cost,
        "ARGON2_MEMORY_COST": RFC_9106_LOW_MEMORY.memory_cost,
        "ARGON2_PARALLELISM": RFC_9106_LOW_MEMORY.parallelism,
        # Порт gRPC-сервера (AuthService, UserService)
        "GRPC_PORT": int(os.environ.get("GRPC_PORT", DEFAULT_GRPC_PORT)),
        "GRPC_MAX_WORKERS": int(os.environ.get("GRPC_MAX_WORKERS", "10")),
        "SQLALCHEMY_DATABASE_URI": database_url(database),
        "SQLALCHEMY_ENGINE_OPTIONS": {
            # Перевіряти з'єднання перед використанням: БД могла перезапуститися
            "pool_pre_ping": True,
            # Час у відповідях завжди в UTC незалежно від налаштувань сервера
            "connect_args": {"options": "-c timezone=UTC"},
        },
    }
