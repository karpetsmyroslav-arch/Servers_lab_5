from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.models import db
from app.user_client import user_service

bp = Blueprint("health", __name__, url_prefix="/healthz")


def utc_timestamp():
    """Поточний час UTC у форматі ISO 8601."""
    return datetime.now(timezone.utc).isoformat()


@bp.get("/live")
def liveness_check():
    """Перевірка життєздатності процесу застосунку (Liveness)."""
    return jsonify({"status": "alive", "timestamp": utc_timestamp()})


def database_available():
    try:
        db.session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        current_app.logger.exception("Database is not available")
        return False
    return True


@bp.get("/ready")
def readiness_check():
    """Перевірка готовності до обробки трафіку (Readiness).

    Без своєї БД або без User Service (через нього перевіряється кожен
    токен) Expense Service не обслужить жодного запиту, тому повертає 503.
    """
    database = database_available()
    users = user_service().is_available()
    body = {
        "status": "ready" if database and users else "not_ready",
        "database": "connected" if database else "unavailable",
        "user_service": "connected" if users else "unavailable",
        "timestamp": utc_timestamp(),
    }
    return jsonify(body), 200 if database and users else 503
