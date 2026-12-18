"""REST: категорії - глобальні (керує адмін) та персональні (власні в кожного)."""

from flask import Blueprint, jsonify

from app import services
from app.schemas import CategorySchema
from app.validation import request_body

bp = Blueprint("categories", __name__)


@bp.get("/category")
def list_categories():
    return jsonify(CategorySchema(many=True).dump(services.list_categories()))


@bp.post("/category")
def create_personal_category():
    """Персональна категорія автора запиту."""
    category = services.create_category(request_body())
    return jsonify(CategorySchema().dump(category)), 201


@bp.post("/category/global")
def create_global_category():
    category = services.create_category(request_body(), is_global=True)
    return jsonify(CategorySchema().dump(category)), 201


@bp.delete("/category/<id:category_id>")
def delete_category(category_id):
    services.delete_category(category_id)
    return "", 204
