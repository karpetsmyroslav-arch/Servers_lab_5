from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from app.config import make_config


def check_timestamp(body):
    timestamp = datetime.fromisoformat(body.pop("timestamp"))
    assert timestamp.utcoffset() == timedelta(0)
    assert abs(datetime.now(timezone.utc) - timestamp) < timedelta(seconds=5)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/healthz/live", {"status": "alive"}),
        ("/healthz/ready", {"status": "ready", "database": "connected"}),
    ],
)
def test_health_endpoint(client, path, expected):
    response = client.get(path)

    assert response.status_code == 200
    assert response.is_json
    body = response.get_json()
    check_timestamp(body)
    assert body == expected


def test_not_ready_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_PORT", "1")
    app = create_app(make_config())
    app.logger.disabled = True

    response = app.test_client().get("/healthz/ready")

    assert response.status_code == 503
    body = response.get_json()
    check_timestamp(body)
    assert body == {"status": "not_ready", "database": "unavailable"}
