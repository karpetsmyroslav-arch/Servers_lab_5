import os

from sqlalchemy import URL, make_url


def database_url(database=None):
    """Адреса БД Expense Service: DATABASE_URL або змінні середовища POSTGRES_*.

    Значення за замовчуванням збігаються з контейнером expense-db у
    docker-compose.yaml (порт 5434 на хості). database замінює назву БД
    (тести працюють з окремою БД).
    """
    if os.environ.get("DATABASE_URL"):
        url = make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql+psycopg")
    else:
        url = URL.create(
            "postgresql+psycopg",
            username=os.environ.get("POSTGRES_USER", "expenses"),
            password=os.environ.get("POSTGRES_PASSWORD", "expenses"),
            host=os.environ.get("POSTGRES_HOST", "localhost"),
            port=int(os.environ.get("POSTGRES_PORT", "5434")),
            database=os.environ.get("POSTGRES_DB", "expenses"),
        )
    return url.set(database=database) if database else url


def make_config(database=None):
    """Налаштування зі змінних середовища.

    Ключа підпису JWT тут немає: токени перевіряє User Service (gRPC).
    """
    return {
        # Адреса gRPC-сервера User Service, host:port
        "USER_SERVICE_GRPC_TARGET": os.environ.get(
            "USER_SERVICE_GRPC_TARGET", "localhost:50051"
        ),
        # Скільки чекати відповіді User Service, перш ніж віддати 503
        "USER_SERVICE_TIMEOUT_SECONDS": float(
            os.environ.get("USER_SERVICE_TIMEOUT_SECONDS", "3")
        ),
        # Найбільша кількість викликів в одному пакетному JSON-RPC запиті
        "JSONRPC_MAX_BATCH": int(os.environ.get("JSONRPC_MAX_BATCH", "50")),
        "SQLALCHEMY_DATABASE_URI": database_url(database),
        "SQLALCHEMY_ENGINE_OPTIONS": {
            # Перевіряти з'єднання перед використанням: БД могла перезапуститися
            "pool_pre_ping": True,
            # Час у відповідях завжди в UTC незалежно від налаштувань сервера
            "connect_args": {"options": "-c timezone=UTC"},
        },
    }
