"""REST: рахунки користувачів (варіант 3) - перегляд і поповнення."""

from flask import Blueprint, jsonify

from app import services
from app.schemas import AccountSchema
from app.validation import request_body

bp = Blueprint("accounts", __name__)


@bp.get("/user/<id:user_id>/account")
def get_account(user_id):
    return jsonify(AccountSchema().dump(services.get_account(user_id)))


@bp.post("/user/<id:user_id>/account/deposit")
def deposit(user_id):
    account = services.deposit(user_id, request_body())
    return jsonify(AccountSchema().dump(account))
