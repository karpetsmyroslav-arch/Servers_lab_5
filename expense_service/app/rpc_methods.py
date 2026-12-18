"""Публічне JSON-RPC 2.0 API Expense Service: POST /rpc.

Методи повторюють REST API і викликають ту саму бізнес-логіку
(app/services.py), тож правила доступу й валідація однакові. Токен -
у заголовку HTTP "Authorization: Bearer <token>", один на весь пакет.

Метод                   params                          REST-аналог
create_record           user_id?, category_id, amount   POST /record
get_record              id                              GET /record/<id>
find_records            user_id?, category_id?          GET /record?...
delete_record           id                              DELETE /record/<id>
list_categories         -                               GET /category
create_category         name                            POST /category
create_global_category  name                            POST /category/global
delete_category         id                              DELETE /category/<id>
get_account             user_id                         GET /user/<id>/account
deposit                 user_id, amount                 POST .../account/deposit
"""

from flask import Blueprint, current_app, jsonify, request

from app import services
from app.jsonrpc import JsonRpcDispatcher, parse_error
from app.models import db
from app.schemas import (
    AccountSchema,
    CategorySchema,
    DepositParamsSchema,
    IdParamsSchema,
    NoParamsSchema,
    RecordSchema,
    StrictRecordFilterSchema,
    UserIdParamsSchema,
)
from app.security import current_caller

bp = Blueprint("jsonrpc", __name__)


def end_call(succeeded):
    """Кожен виклик - окрема транзакція: помилка одного не зачіпає інших."""
    if succeeded:
        db.session.commit()
    else:
        db.session.rollback()


rpc = JsonRpcDispatcher(after_call=end_call)


def load_params(schema, params):
    """Спершу аутентифікація (-32001), потім перевірка params (-32602)."""
    current_caller()
    return schema.load(params)


@rpc.method("create_record")
def create_record(params):
    created = services.create_record(params)
    record = RecordSchema().dump(created.record)
    return {
        "record_id": record.pop("id"),
        "status": "created",
        **record,
        "remaining_balance": str(created.remaining_balance),
    }


@rpc.method("get_record")
def get_record(params):
    record_id = load_params(IdParamsSchema(), params)["id"]
    return RecordSchema().dump(services.get_record(record_id))


@rpc.method("find_records")
def find_records(params):
    records = services.find_records(lambda: StrictRecordFilterSchema().load(params))
    return RecordSchema(many=True).dump(records)


@rpc.method("delete_record")
def delete_record(params):
    record_id = load_params(IdParamsSchema(), params)["id"]
    services.delete_record(record_id)
    return {"record_id": record_id, "status": "deleted"}


@rpc.method("list_categories")
def list_categories(params):
    load_params(NoParamsSchema(), params)
    return CategorySchema(many=True).dump(services.list_categories())


@rpc.method("create_category")
def create_category(params):
    return CategorySchema().dump(services.create_category(params))


@rpc.method("create_global_category")
def create_global_category(params):
    return CategorySchema().dump(services.create_category(params, is_global=True))


@rpc.method("delete_category")
def delete_category(params):
    category_id = load_params(IdParamsSchema(), params)["id"]
    services.delete_category(category_id)
    return {"category_id": category_id, "status": "deleted"}


@rpc.method("get_account")
def get_account(params):
    user_id = load_params(UserIdParamsSchema(), params)["user_id"]
    return AccountSchema().dump(services.get_account(user_id))


@rpc.method("deposit")
def deposit(params):
    user_id = load_params(DepositParamsSchema(), params)["user_id"]
    account = services.deposit(user_id, {"amount": params["amount"]})
    return AccountSchema().dump(account)


@bp.post("/rpc")
def rpc_endpoint():
    """Single або batch запит JSON-RPC 2.0."""
    try:
        payload = current_app.json.loads(request.get_data())
    except ValueError:  # також JSONDecodeError і UnicodeDecodeError
        return jsonify(parse_error())
    body = rpc.handle(payload, max_batch=current_app.config["JSONRPC_MAX_BATCH"])
    if body is None:
        return "", 204
    return jsonify(body)
