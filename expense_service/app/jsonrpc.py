"""JSON-RPC 2.0 over HTTP (https://www.jsonrpc.org/specification).

Протокол без прив'язки до конкретних методів: розбір запиту, поодинокі
(single) і пакетні (batch) виклики, сповіщення (notifications), коди помилок.
Методи Expense Service зареєстровано в app/rpc_methods.py.

- Тіло - один об'єкт запиту або масив об'єктів (batch). Відповідь на batch -
  масив відповідей лише на виклики з id; порядок збігається з порядком
  викликів, хоча специфікація цього не вимагає.
- Виклик без члена "id" - сповіщення: він виконується, але відповіді немає.
  Якщо відповідати нічим (лише сповіщення), HTTP-статус 204 без тіла.
- Кожен виклик пакета - окрема транзакція: помилка одного не скасовує інших.
- Параметри - лише іменовані (об'єкт params); масив дає -32602.
- HTTP-статус завжди 200 (або 204): помилки передаються в тілі.
"""

import logging
from collections.abc import Callable
from decimal import Decimal

from app.errors import describe

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

# Помилки застосунку: діапазон -32000..-32099 специфікація залишає для
# помилок, визначених реалізацією. Код - за HTTP-статусом тієї самої помилки
# в REST API, а data.error - той самий код, що й у REST ("forbidden" тощо).
APPLICATION_ERRORS = {
    400: -32000,  # бізнес-правило: insufficient_funds, balance_limit_exceeded
    401: -32001,  # немає токена або він недійсний
    403: -32003,  # роль не дозволяє
    404: -32004,  # об'єкт не існує або чужий
    409: -32009,
    502: -32050,  # User Service недоступний або відповів помилкою
    503: -32050,
}

NO_ID = object()  # у запиту немає члена "id": це сповіщення

logger = logging.getLogger(__name__)


class RpcError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_json(self):
        error = {"code": self.code, "message": self.message}
        if self.data is not None:
            error["data"] = self.data
        return error


def to_rpc_error(exception) -> RpcError:
    """Виняток бізнес-логіки -> об'єкт помилки JSON-RPC."""
    if isinstance(exception, RpcError):
        return exception
    info = describe(exception)
    if info is None:
        logger.exception("Unhandled error in JSON-RPC method")
        return RpcError(INTERNAL_ERROR, "Internal error")
    data = {"error": info.error, **info.extra}
    # Невалідні параметри: помилки схеми і посилання на неіснуючі об'єкти
    if info.status == 400 and info.error == "invalid_request":
        if "errors" in info.extra:
            return RpcError(INVALID_PARAMS, "Invalid params", data)
        return RpcError(INVALID_PARAMS, info.message, data)
    code = APPLICATION_ERRORS.get(info.status, -32000)
    return RpcError(code, info.message, data)


def normalize_id(value):
    """id запиту, якщо він допустимий (рядок, число або null), інакше NO_ID.

    Числа з JSON приходять як int або Decimal (app/json_provider.py).
    true/false - не числа, хоч у Python bool і є підкласом int.
    """
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, Decimal) and value.is_finite():
        return int(value) if value == value.to_integral_value() else float(value)
    return NO_ID


def response(request_id, *, result=None, error: RpcError | None = None):
    body = {"jsonrpc": "2.0"}
    if error is None:
        body["result"] = result
    else:
        body["error"] = error.to_json()
    body["id"] = request_id
    return body


class JsonRpcDispatcher:
    def __init__(self, *, after_call: Callable[[bool], None] | None = None):
        self.methods: dict[str, Callable[[dict], object]] = {}
        # Викликається після кожного методу з ознакою успіху (commit/rollback)
        self.after_call = after_call or (lambda succeeded: None)

    def method(self, name):
        """Декоратор: реєструє функцію params -> result як метод JSON-RPC."""

        def register(function):
            if name in self.methods or name.startswith("rpc."):
                raise ValueError(f"Invalid or duplicate method name {name!r}")
            self.methods[name] = function
            return function

        return register

    def handle(self, payload, *, max_batch=50):
        """Розібраний JSON тіла -> тіло відповіді або None (відповідати нічим)."""
        if isinstance(payload, list):
            return self.handle_batch(payload, max_batch)
        return self.handle_call(payload)

    def handle_batch(self, calls, max_batch):
        if not calls:
            return response(None, error=RpcError(INVALID_REQUEST, "Invalid Request"))
        if len(calls) > max_batch:
            return response(
                None,
                error=RpcError(
                    INVALID_REQUEST,
                    f"Invalid Request: batch is limited to {max_batch} calls",
                ),
            )
        responses = [self.handle_call(call) for call in calls]
        return [item for item in responses if item is not None] or None

    def handle_call(self, call):
        if not isinstance(call, dict):
            return response(None, error=RpcError(INVALID_REQUEST, "Invalid Request"))

        request_id = normalize_id(call["id"]) if "id" in call else NO_ID
        is_notification = "id" not in call
        reply_id = None if request_id is NO_ID else request_id

        if "id" in call and request_id is NO_ID:
            return response(None, error=RpcError(INVALID_REQUEST, "Invalid Request"))
        params = call.get("params", {})
        if (
            call.get("jsonrpc") != "2.0"
            or not isinstance(call.get("method"), str)
            or not isinstance(params, dict | list)
        ):
            # Невалідний запит отримує відповідь, навіть якщо в ньому немає id
            return response(
                reply_id, error=RpcError(INVALID_REQUEST, "Invalid Request")
            )

        result, error = self.invoke(call["method"], params)
        if is_notification:
            return None
        return response(reply_id, result=result, error=error)

    def invoke(self, name, params):
        function = self.methods.get(name)
        if function is None:
            return None, RpcError(
                METHOD_NOT_FOUND, "Method not found", {"method": name}
            )
        if isinstance(params, list):
            return None, RpcError(
                INVALID_PARAMS,
                "Invalid params: only named params (an object) are supported",
            )
        try:
            result = function(params)
        except Exception as exception:  # noqa: BLE001 - кожна помилка стає error
            self.after_call(False)
            return None, to_rpc_error(exception)
        self.after_call(True)
        return result, None


def parse_error():
    return response(None, error=RpcError(PARSE_ERROR, "Parse error"))
