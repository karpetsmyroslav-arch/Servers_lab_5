from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from tests.conftest import make_test_config


def check_timestamp(body):
    timestamp = datetime.fromisoformat(body.pop("timestamp"))
    assert timestamp.utcoffset() == timedelta(0)
    assert abs(datetime.now(timezone.utc) - timestamp) < timedelta(seconds=5)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/healthz/live", {"status": "alive"}),
        (
            "/healthz/ready",
            {"status": "ready", "database": "connected", "user_service": "connected"},
        ),
    ],
)
def test_health_endpoint(client, path, expected):
    response = client.get(path)

    assert response.status_code == 200
    assert response.is_json
    body = response.get_json()
    check_timestamp(body)
    assert body == expected


def test_not_ready_without_database(monkeypatch, fake_user_service):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_PORT", "1")
    app = create_app({"USER_SERVICE_GRPC_TARGET": fake_user_service.target})
    app.logger.disabled = True

    response = app.test_client().get("/healthz/ready")

    assert response.status_code == 503
    body = response.get_json()
    check_timestamp(body)
    assert body == {
        "status": "not_ready",
        "database": "unavailable",
        "user_service": "connected",
    }


def test_not_ready_without_user_service(app):
    unavailable = create_app(make_test_config("127.0.0.1:1"))

    response = unavailable.test_client().get("/healthz/ready")

    assert response.status_code == 503
    assert response.get_json()["user_service"] == "unavailable"
    assert response.get_json()["database"] == "connected"
