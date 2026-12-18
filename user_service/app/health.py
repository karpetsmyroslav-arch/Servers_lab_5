from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.models import db

bp = Blueprint("health", __name__, url_prefix="/healthz")


def utc_timestamp():
    """Поточний час UTC у форматі ISO 8601."""
    return datetime.now(timezone.utc).isoformat()


@bp.get("/live")
def liveness_check():
    """Перевірка життєздатності процесу застосунку (Liveness)."""
    return jsonify({"status": "alive", "timestamp": utc_timestamp()})


@bp.get("/ready")
def readiness_check():
    """Перевірка готовності застосунку до обробки трафіку (Readiness).

    Без доступної БД застосунок не може обробляти запити, тому повертає 503.
    """
    try:
        db.session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        current_app.logger.exception("Database is not available")
        body = {"status": "not_ready", "database": "unavailable"}
        return jsonify(body | {"timestamp": utc_timestamp()}), 503
    body = {"status": "ready", "database": "connected"}
    return jsonify(body | {"timestamp": utc_timestamp()})
