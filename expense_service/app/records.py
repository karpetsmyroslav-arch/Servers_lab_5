"""REST: записи про витрати."""

from flask import Blueprint, jsonify, request, url_for

from app import services
from app.schemas import RecordFilterSchema, RecordSchema
from app.validation import request_body

bp = Blueprint("records", __name__)


def created_record_body(created):
    """Запис і залишок на рахунку після списання."""
    return RecordSchema().dump(created.record) | {
        "remaining_balance": str(created.remaining_balance)
    }


@bp.get("/record")
def find_records():
    """Фільтр у query-рядку; невідомі параметри ігноруються."""
    records = services.find_records(lambda: RecordFilterSchema().load(request.args))
    return jsonify(RecordSchema(many=True).dump(records))


@bp.get("/record/<id:record_id>")
def get_record(record_id):
    return jsonify(RecordSchema().dump(services.get_record(record_id)))


@bp.post("/record")
def create_record():
    created = services.create_record(request_body())
    location = url_for("records.get_record", record_id=created.record.id)
    return jsonify(created_record_body(created)), 201, {"Location": location}


@bp.delete("/record/<id:record_id>")
def delete_record(record_id):
    services.delete_record(record_id)
    return "", 204
