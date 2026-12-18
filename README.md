# Лабораторна робота №5. Мікросервісна декомпозиція

Монолітний API обліку витрат з лабораторної №4 розділено на два автономні мікросервіси з власними базами даних PostgreSQL:

- **User Service** зберігає користувачів, перевіряє логін і пароль, видає Access JWT і перевіряє токени. Має REST API та gRPC-сервер.
- **Expense Service** відповідає за категорії, рахунки та записи витрат. Має REST API і публічне JSON-RPC 2.0 API (`POST /rpc`). Кожен токен і кожного користувача він перевіряє синхронним gRPC-викликом до User Service.

> *Адміністратум більше не тримає Літанію Боргів в одній книзі з Реєстром Душ: тепер це дві окремі кузні з власними архівами. Між ними зв'язок через астропатичний канал gRPC. Перш ніж записати витрату, кузня Боргів питає Реєстр, чи існує такий сервітор і чи має печатку. Печатка йде поряд з питанням, у Metadata.*

| № | Критерій | Як реалізовано |
| --- | --- | --- |
| 1 | Мікросервісна декомпозиція | [`docker-compose.yaml`](docker-compose.yaml): `user-service` + `user-db`, `expense-service` + `expense-db`. Кожна БД у власній мережі Docker, тож другий сервіс до неї не дістається. Ключ підпису JWT є лише в User Service |
| 2 | gRPC & Protobuf | Контракт [`proto/auth.proto`](proto/auth.proto), stubs генерує [`proto/generate.py`](proto/generate.py) (у Docker під час збірки). Синхронні виклики `ValidateToken`, `ValidateUser`, `GetUser` по HTTP/2 |
| 3 | gRPC Interceptors | Серверний [`RBACServerInterceptor`](user_service/app/interceptors.py) перевіряє токен з Metadata і ролі для кожного методу. Клієнтський [`AuthMetadataClientInterceptor`](expense_service/app/user_client.py) додає токен у Metadata і задає deadline |
| 4 | JSON-RPC 2.0 Batch | [`POST /rpc`](expense_service/app/jsonrpc.py): single, batch, сповіщення, усі коди помилок специфікації, 10 методів ([`rpc_methods.py`](expense_service/app/rpc_methods.py)) |
| 5 | Bruno OpenCollection | [`bruno_collection/`](bruno_collection): REST обох сервісів, папка **JSON-RPC** (single і batch payloads), папка **gRPC** з контрактом `auth.proto` |

## Архітектура

```mermaid
flowchart TB
    client["Клієнт: Bruno / Postman / Frontend"]

    subgraph US["User Service"]
        urest["REST API :8081<br/>/register, /login, /users, /user/&lt;id&gt;"]
        ugrpc["gRPC Server :50051<br/>AuthService, UserService<br/>+ RBACServerInterceptor"]
    end
    udb[("PostgreSQL<br/>user-db")]

    subgraph ES["Expense Service"]
        erest["REST API :8080<br/>/record, /category, /user/&lt;id&gt;/account"]
        erpc["JSON-RPC 2.0<br/>POST /rpc (single і batch)"]
        eclient["gRPC Client<br/>+ AuthMetadataClientInterceptor"]
    end
    edb[("PostgreSQL<br/>expense-db")]

    client -- "1. REST: POST /login → JWT" --> urest
    client -- "2. REST + Authorization: Bearer" --> erest
    client -- "3. JSON-RPC + Authorization: Bearer" --> erpc
    erest --> eclient
    erpc --> eclient
    eclient -- "4. gRPC / HTTP/2 / Protobuf<br/>metadata: authorization = Bearer" --> ugrpc
    urest --> udb
    ugrpc --> udb
    erest --> edb
    erpc --> edb
```

Порти вказано для хоста, за замовчуванням. У Compose три мережі: `user-data` (user-db і user-service), `expense-data` (expense-db і expense-service) та `services` для gRPC між сервісами. Порт gRPC 50051 відкрито на хості лише на `127.0.0.1`, для ручного тестування.

### Створення витрати

```mermaid
sequenceDiagram
    actor C as Клієнт (Bruno / Postman)
    participant E as Expense Service
    participant I as gRPC Client Interceptor
    participant U as User Service (gRPC Server)
    participant D as Expense DB (PostgreSQL)

    C->>E: POST /record (або POST /rpc) + Authorization: Bearer <token>
    E->>I: AuthService.ValidateToken(token)
    I->>U: + metadata authorization, deadline 3 с
    U-->>E: {is_valid: true, user_id, roles: ["user"]}
    Note over E: роль user або admin, інакше 403 / -32003
    E->>I: UserService.ValidateUser({user_id})
    I->>U: + metadata authorization = Bearer <token>
    Note over U: RBACServerInterceptor: перевірка JWT і ролі
    U-->>E: UserResponse{exists: true, role: "user"}
    alt Користувач існує й автор має права
        E->>D: SELECT ... FOR UPDATE, UPDATE accounts, INSERT INTO records
        D-->>E: OK (record_id)
        E-->>C: 201 Created / JSON-RPC result
    else Користувача не знайдено або бракує прав
        E-->>C: 400 / 403 або JSON-RPC error (-32602 / -32003)
    end
```

Токен перевіряється один раз на HTTP-запит. Пакетний JSON-RPC з десятьма викликами робить один `ValidateToken`, а потім `ValidateUser` для кожного `create_record` і `deposit`.

## gRPC

### Контракт ([`proto/auth.proto`](proto/auth.proto))

```protobuf
service AuthService {
  rpc ValidateToken (ValidateTokenRequest) returns (ValidateTokenResponse);
}

service UserService {
  rpc ValidateUser (UserRequest) returns (UserResponse);  // ролі user, admin
  rpc GetUser (UserRequest) returns (UserResponse);       // ролі user, auditor, admin
}

message ValidateTokenRequest  { string token = 1; }
message ValidateTokenResponse { bool is_valid = 1; string user_id = 2; repeated string roles = 3; string message = 4; }
message UserRequest           { int64 user_id = 1; }
message UserResponse          { bool exists = 1; int64 user_id = 2; string role = 3; }
```

`AuthService` - контракт із завдання. До нього додано поле `message` з причиною відмови (`Access token has expired` тощо), яку Expense Service передає клієнту в `401`. `UserService.ValidateUser` - виклик з діаграми послідовності. `GetUser` - той самий запит для читання, бо аудитору треба бачити рахунки, але не змінювати їх.

| Метод | Хто викликає | Що перевіряє |
| --- | --- | --- |
| `ValidateToken` | Expense Service, на кожен HTTP-запит | Підпис (лише HS256), строк дії, тип `access`, що власник існує і його роль збігається з claim `roles`. Недійсний токен - `is_valid: false` з причиною, а не помилка gRPC |
| `ValidateUser` | Перед `create_record` і `deposit` | Користувач існує, і автор токена може змінювати його дані: `user` - лише себе, `admin` - будь-кого |
| `GetUser` | Перед переглядом чужого рахунку | Користувач існує, і автор токена може його бачити: `user` - лише себе, `auditor`, `admin` - будь-кого |

Чужий користувач для звичайного користувача виглядає як неіснуючий (`exists: false`). Так id інших користувачів не розкриваються, як і в REST API.

### Генерація stubs

```bash
python proto/generate.py user_service      # створює user_service/auth_grpc/
python proto/generate.py expense_service   # створює expense_service/auth_grpc/
```

Скрипт викликає `grpc_tools.protoc` і створює пакет `auth_grpc` з модулями `auth_pb2.py` (повідомлення), `auth_pb2_grpc.py` (stubs і базові класи серверів) та `auth_pb2.pyi` (типи для IDE). Імпорти в згенерованому коді мають вигляд `from auth_grpc import auth_pb2`, тож пакет працює без правок `sys.path`. Згенерований код не зберігається в репозиторії (`.gitignore`): Docker генерує його під час збірки, CI - перед тестами. Версію `grpcio-tools` закріплено в `requirements.txt` кожного сервісу разом з `protobuf`, тож згенерований код завжди сумісний з бібліотекою.

### Перехоплювачі

**Серверний** - [`RBACServerInterceptor`](user_service/app/interceptors.py), за зразком із завдання. Карта `METHOD_ROLES` ([`grpc_server.py`](user_service/app/grpc_server.py)) задає для кожного методу ролі, яким він дозволений:

```python
METHOD_ROLES = {
    "/auth.AuthService/ValidateToken": None,  # публічний
    "/auth.UserService/ValidateUser": frozenset(WRITE_ROLES),  # user, admin
    "/auth.UserService/GetUser": frozenset(ALL_ROLES),  # user, auditor, admin
}
```

| Ситуація | Статус gRPC |
| --- | --- |
| Немає metadata `authorization: Bearer <token>` | `UNAUTHENTICATED` |
| Токен недійсний, прострочений, власника видалено чи змінено роль | `UNAUTHENTICATED` з причиною |
| Роль не дозволяє метод (аудитор викликає `ValidateUser`) | `PERMISSION_DENIED`, `Access denied by gRPC RBAC Interceptor` |
| Методу немає в карті | `PERMISSION_DENIED` - deny by default, новий метод не стане публічним випадково |

Відмінності від прикладу в завданні:

- `grpc.ServicerContext()` не можна створити вручну. Перехоплювач повертає обробник, який завершує виклик через `context.abort(...)`.
- Перевірка токена звертається до БД, тому виконується в потоці обробника, а не в `intercept_service`: gRPC викликає `intercept_service` у потоці прийому запитів.
- Автор виклику передається методу через `contextvars` (`current_caller()`).

**Клієнтський** - [`AuthMetadataClientInterceptor`](expense_service/app/user_client.py). Додає до кожного виклику metadata `authorization: Bearer <токен автора HTTP-запиту>` і deadline `USER_SERVICE_TIMEOUT_SECONDS` (3 с). Код, що робить виклики, токен окремо не передає.

### Помилки gRPC у відповідях Expense Service

| Статус gRPC | REST | JSON-RPC |
| --- | --- | --- |
| `UNAUTHENTICATED` | `401 invalid_token` | `-32001` |
| `PERMISSION_DENIED` | `403 forbidden` | `-32003` |
| `UNAVAILABLE`, `DEADLINE_EXCEEDED` | `503 user_service_unavailable` | `-32050` |
| Інший | `502 bad_gateway` | `-32050` |

Канал gRPC створюється ліниво, окремо в кожному воркері gunicorn: канали не можна переносити між процесами через `fork`.

### Запуск gRPC-сервера

User Service у контейнері запускає [`python -m app.serve`](user_service/app/serve.py). gRPC-сервер працює в головному процесі, а REST API - у дочірньому процесі gunicorn. `docker stop` коректно зупиняє обидва. Якщо gunicorn завершився сам, контейнер виходить, і Docker перезапускає його цілком. Healthcheck ([`app/healthcheck.py`](user_service/app/healthcheck.py)) перевіряє і `/healthz/ready`, і gRPC-порт.

## JSON-RPC 2.0: `POST /rpc`

Публічне API Expense Service за [специфікацією JSON-RPC 2.0](https://www.jsonrpc.org/specification). Токен передається в заголовку `Authorization: Bearer <token>`, один на весь пакет.

### Методи

| Метод | `params` | REST-аналог |
| --- | --- | --- |
| `create_record` | `user_id?`, `category_id`, `amount` | `POST /record` |
| `get_record` | `id` | `GET /record/<id>` |
| `find_records` | `user_id?`, `category_id?` | `GET /record?...` |
| `delete_record` | `id` | `DELETE /record/<id>` |
| `list_categories` | - | `GET /category` |
| `create_category` | `name` | `POST /category` |
| `create_global_category` | `name` | `POST /category/global` |
| `delete_category` | `id` | `DELETE /category/<id>` |
| `get_account` | `user_id` | `GET /user/<id>/account` |
| `deposit` | `user_id`, `amount` | `POST /user/<id>/account/deposit` |

REST і JSON-RPC викликають ту саму бізнес-логіку ([`app/services.py`](expense_service/app/services.py)), тому правила доступу, валідація й повідомлення в них однакові.

### Batch-запит із завдання

```http
POST /rpc
Authorization: Bearer eyJhbGciOiJIUzI1NiIs...
Content-Type: application/json

[
  {"jsonrpc": "2.0", "method": "create_record", "params": {"user_id": 1, "category_id": 2, "amount": 100.0}, "id": 1},
  {"jsonrpc": "2.0", "method": "create_record", "params": {"user_id": 1, "category_id": 3, "amount": 45.5}, "id": 2}
]
```

```json
[
  {"jsonrpc": "2.0", "result": {"record_id": 101, "status": "created", "user_id": 1, "category_id": 2, "created_at": "2026-12-18T14:05:09.315923+00:00", "amount": "100.00", "remaining_balance": "900.00"}, "id": 1},
  {"jsonrpc": "2.0", "result": {"record_id": 102, "status": "created", "user_id": 1, "category_id": 3, "created_at": "2026-12-18T14:05:09.333441+00:00", "amount": "45.50", "remaining_balance": "854.50"}, "id": 2}
]
```

Окрім `record_id` і `status` із завдання, результат містить сам запис і залишок на рахунку.

### Правила обробки

- **Single** - тіло є об'єктом, відповідь теж об'єкт. **Batch** - тіло є масивом, відповідь є масивом відповідей у тому ж порядку.
- **Сповіщення** (виклик без члена `id`) виконується, але відповіді на нього немає. Якщо в пакеті лише сповіщення, сервер відповідає `204 No Content` без тіла, а не порожнім масивом.
- **Кожен виклик пакета - окрема транзакція.** Помилка одного виклику (наприклад, бракує коштів) не скасовує решту.
- Порожній масив - одна помилка `-32600`. Пакет обмежено 50 викликами (`JSONRPC_MAX_BATCH`).
- `params` - лише іменовані (об'єкт). Масив дає `-32602`.
- `id` - рядок, число або `null`. `true`, масив чи об'єкт у `id` - `-32600` з `id: null`.
- HTTP-статус завжди `200` (або `204`): помилки передаються в тілі.

### Коди помилок

| Код | Значення | Приклад |
| --- | --- | --- |
| `-32700` | Parse error | Тіло - не JSON |
| `-32600` | Invalid Request | Немає `"jsonrpc": "2.0"` чи `method`, порожній batch |
| `-32601` | Method not found | `"method": "drop_database"` |
| `-32602` | Invalid params | Невалідні або невідомі поля, неіснуюча категорія; `data.errors` - помилки по полях |
| `-32603` | Internal error | Непередбачена помилка; деталі лише в журналі сервера |
| `-32000` | Порушення бізнес-правила | `insufficient_funds`, `balance_limit_exceeded` |
| `-32001` | Unauthorized | Немає токена або він недійсний |
| `-32003` | Forbidden | Аудитор намагається записати |
| `-32004` | Not found | Неіснуючий або чужий об'єкт |
| `-32050` | User Service недоступний | gRPC `UNAVAILABLE`, `DEADLINE_EXCEEDED` |

Коди застосунку лежать у діапазоні `-32000..-32099`, який специфікація відводить для помилок, визначених реалізацією. У `error.data.error` той самий код, що й у REST (`forbidden`, `insufficient_funds`, ...):

```json
{"jsonrpc": "2.0", "error": {"code": -32003, "message": "Access denied: insufficient privileges", "data": {"error": "forbidden"}}, "id": 2}
```

У діаграмі із завдання для відсутніх прав вказано `-32600`. Цей код специфікація залишає для структурно невалідного запиту, тож для прав використано окремий `-32003`.

## Розподіл даних між сервісами

| Дані | Сервіс | Таблиці |
| --- | --- | --- |
| Користувачі, хеші паролів (Argon2id), ролі | User Service | `users` |
| Категорії, рахунки, витрати | Expense Service | `categories`, `accounts`, `records` |

- **Немає зовнішніх ключів між БД.** `records.user_id`, `accounts.user_id`, `categories.owner_id` - звичайні числа. Існування користувача перевіряється gRPC-викликом. Єдиний зовнішній ключ, `records.category_id → categories.id`, працює всередині Expense Service.
- **Рахунок створюється при першому зверненні.** User Service нічого не знає про рахунки, тож реєстрація лише створює користувача. Expense Service створює рахунок з нульовим балансом, щойно користувач вперше звертається до рахунку чи витрат (`INSERT ... ON CONFLICT DO NOTHING`, тож паралельні звернення не створять двох рахунків).
- **Видалення користувача.** `DELETE /user/<id>` видаляє користувача в User Service. Його рахунок, витрати й персональні категорії лишаються в БД Expense Service, але стають недоступними: його токен перестає діяти (`ValidateToken`), а `GetUser`/`ValidateUser` повертають `exists: false`, тож рахунок дає `404`. PostgreSQL не перевикористовує id, тому ці дані не дістануться новому користувачу. Каскадного видалення між сервісами немає: для цього потрібна асинхронна подія (черга повідомлень), що виходить за межі цієї роботи.
- **Ключ JWT лише в User Service.** Expense Service не може ні видати, ні сам перевірити токен. Тому зміна ролі чи видалення користувача одразу діють і в Expense Service.

## REST API

### User Service (`http://localhost:8081`)

| Ендпоінт | Призначення | Успіх | Помилки |
| --- | --- | --- | --- |
| `POST /register` | Реєстрація (роль `user`) | `201` | `400`, `409` |
| `POST /login` | Вхід, видача Access JWT | `200` | `400`, `401` |
| `GET /users` | Список користувачів (auditor, admin) | `200` | `401`, `403` |
| `GET /user/<user_id>` | Профіль (user - лише свій) | `200` | `401`, `404` |
| `PATCH /user/<user_id>/role` | Змінити роль (admin) | `200` | `400`, `401`, `403`, `404` |
| `DELETE /user/<user_id>` | Видалити користувача (admin) | `204` | `401`, `403`, `404` |
| `GET /healthz/live`, `GET /healthz/ready` | Стан сервісу | `200` | `503` |

### Expense Service (`http://localhost:8080`)

| Ендпоінт | Призначення | Успіх | Помилки |
| --- | --- | --- | --- |
| `GET /category` | Доступні категорії | `200` | `401` |
| `POST /category` | Персональна категорія | `201` | `400`, `401`, `403` |
| `POST /category/global` | Глобальна категорія (admin) | `201` | `400`, `401`, `403` |
| `DELETE /category/<category_id>` | Видалити категорію та її записи | `204` | `401`, `403`, `404` |
| `GET /user/<user_id>/account` | Рахунок | `200` | `401`, `404` |
| `POST /user/<user_id>/account/deposit` | Поповнити рахунок | `200` | `400`, `401`, `403`, `404` |
| `GET /record?user_id=X&category_id=Y` | Записи за фільтром | `200` | `400`, `401`, `404` |
| `GET /record/<record_id>` | Один запис | `200` | `401`, `404` |
| `POST /record` | Створити запис і списати суму з рахунку | `201` | `400`, `401`, `403` |
| `DELETE /record/<record_id>` | Видалити запис | `204` | `401`, `403`, `404` |
| `POST /rpc` | JSON-RPC 2.0, single і batch | `200`, `204` | у тілі |
| `GET /healthz/live`, `GET /healthz/ready` | Стан сервісу (ready - БД і User Service) | `200` | `503` |

Тіла запитів, формат помилок, матриця доступу ролей `user` / `auditor` / `admin` і правила валідації сум такі самі, як у лабораторній №4. Якщо User Service недоступний, Expense Service відповідає `503 user_service_unavailable`.

## Запуск через Docker Compose

Потрібні [Git](https://git-scm.com/) та [Docker](https://docs.docker.com/get-docker/) із Compose v2.

```bash
cp .env.example .env
# впишіть у .env ключ JWT_SECRET_KEY, наприклад згенерований так:
python -c "import secrets; print(secrets.token_urlsafe(48))"

docker compose up --build --detach --wait
docker compose exec user-service flask users create admin --role admin
```

| Сервіс | Адреса на хості |
| --- | --- |
| Expense Service (REST, JSON-RPC) | `http://localhost:8080` |
| User Service (REST) | `http://localhost:8081` |
| User Service (gRPC) | `localhost:50051` |
| БД User Service / Expense Service | `localhost:5433` / `localhost:5434` |

Зупинити: `docker compose down`. Дані лежать у томах `user-pgdata` і `expense-pgdata`. Видалити їх: `docker compose down -v`.

### Змінні середовища (`.env`)

| Змінна | За замовчуванням | Призначення |
| --- | --- | --- |
| `JWT_SECRET_KEY` | **немає, обов'язкова** | Ключ підпису JWT (HS256), щонайменше 32 символи. Потрібен лише User Service |
| `JWT_ACCESS_TOKEN_EXPIRES_MINUTES` | `60` | Строк дії Access Token |
| `EXPENSE_SERVICE_PORT`, `USER_SERVICE_PORT`, `USER_GRPC_PORT` | `8080`, `8081`, `50051` | Порти сервісів на хості |
| `USER_DB_PORT`, `EXPENSE_DB_PORT` | `5433`, `5434` | Порти БД на хості |
| `USER_DB_USER`, `USER_DB_PASSWORD`, `USER_DB_NAME` | `users` | БД User Service |
| `EXPENSE_DB_USER`, `EXPENSE_DB_PASSWORD`, `EXPENSE_DB_NAME` | `expenses` | БД Expense Service |

Усередині контейнерів також використовуються `USER_SERVICE_GRPC_TARGET` (`user-service:50051`), `USER_SERVICE_TIMEOUT_SECONDS` (`3`), `GRPC_PORT` (`50051`) і `JSONRPC_MAX_BATCH` (`50`).

### Ручна перевірка gRPC

```bash
grpcurl -plaintext -import-path proto -proto auth.proto \
  -d '{"token": "<token>"}' localhost:50051 auth.AuthService/ValidateToken

grpcurl -plaintext -import-path proto -proto auth.proto \
  -H 'authorization: Bearer <token>' -d '{"user_id": 1}' \
  localhost:50051 auth.UserService/ValidateUser
```

[`scripts/grpc-smoke.sh`](scripts/grpc-smoke.sh) проганяє повний сценарій: дійсний і недійсний токен, свій і чужий користувач, адмін, запит без токена, аудитор і `PERMISSION_DENIED`, токен після зміни ролі. Він використовує grpcurl з Docker-образу (потрібні `curl` і `jq`): `ADMIN_PASSWORD=... sh scripts/grpc-smoke.sh`.

## Тести

Тести кожного сервісу працюють з окремою тестовою БД свого сервісу (`users_test`, `expenses_test`). Схему створюють міграції: на старті вони проганяються вгору, вниз до нуля і знову вгору.

```bash
docker compose up --detach --wait user-db expense-db

python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\Activate.ps1
pip install -r user_service/requirements.txt -r expense_service/requirements.txt -r requirements-dev.txt
# на Windows додайте: -r requirements-windows.txt
python proto/generate.py user_service && python proto/generate.py expense_service

cd user_service && pytest && cd ..
cd expense_service && pytest && cd ..
ruff check . && ruff format --check .
```

| Сервіс | Тестів | Що перевіряють |
| --- | --- | --- |
| User Service | 179 | Реєстрація, вхід, JWT, Argon2id і RBAC з лабораторної №4. [`test_grpc.py`](user_service/tests/test_grpc.py) - справжній gRPC-сервер на вільному порту: `ValidateToken` (дійсний, підроблений, `alg: none`, прострочений токен, токен видаленого користувача, токен після зміни ролі), `ValidateUser`/`GetUser` для кожної ролі, перехоплювач (немає metadata, недійсний токен, `PERMISSION_DENIED` для аудитора, deny by default, кожен метод контракту має правило доступу) |
| Expense Service | 248 | Категорії, рахунки, витрати й матриця доступу через gRPC. User Service у цих тестах замінює `FakeUserService`: справжній gRPC-сервер з тим самим контрактом, тож працюють клієнт, клієнтський перехоплювач і HTTP/2. [`test_auth.py`](expense_service/tests/test_auth.py) - токен у metadata, порядок викликів з діаграми, `503` без User Service, відповідність статусів gRPC і HTTP. [`test_jsonrpc.py`](expense_service/tests/test_jsonrpc.py) - приклад із завдання, приклади зі специфікації (розділ 7), усі коди помилок, сповіщення, пакет з помилками, ліміт пакета, одна перевірка токена на пакет |

## Колекція Bruno

[`bruno_collection/`](bruno_collection) у форматі OpenCollection (YAML), для Bruno 3 або новішого. Середовище `local` має змінні `expense_url`, `user_url`, `grpc_url`.

| Папка | Що робить |
| --- | --- |
| Health | `healthz` обох сервісів; readiness Expense Service включає з'єднання з User Service |
| Auth, Users | User Service: реєстрація, вхід, ролі, профілі |
| Categories, Records, Accounts | REST Expense Service від імені різних ролей; токени перевіряються через gRPC |
| **JSON-RPC** | Single-виклики, batch із завдання (два `create_record`), пакет з результатами, помилками й сповіщенням, пакет аудитора (`-32003`), parse error, порожній пакет, пакет лише зі сповіщень (`204`) |
| **gRPC** | `ValidateToken` (дійсний і недійсний токен), `ValidateUser` (свій id, чужий id, адмін, аудитор - `PERMISSION_DENIED`), `GetUser` (аудитор, без токена - `UNAUTHENTICATED`) |
| Cleanup | Адміністратор видаляє користувачів; їхній токен і рахунок стають недоступними в Expense Service |

```bash
docker compose exec user-service flask users create admin --role admin --password admin-password-change-me
cd bruno_collection
npx @usebruno/cli run --env local --exclude-tags=grpc
```

Bruno CLI не виконує gRPC-запити (вони позначені тегом `grpc`), тож папку **gRPC** запускайте в застосунку Bruno. Контракт підключено в `opencollection.yml` (`config.protobuf`). У CI той самий gRPC-сценарій перевіряє `scripts/grpc-smoke.sh`.

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml):

1. **Lint** - `ruff check` і `ruff format --check` для всього репозиторію.
2. **Tests** (matrix: `user_service`, `expense_service`) - кожен сервіс зі своїм PostgreSQL: генерація stubs, pytest, `flask db upgrade` і `flask db check`.
3. **Docker Compose, Bruno and gRPC** - збирає обидва образи, піднімає стек, перевіряє, що БД ізольовані (у кожній лише таблиці свого сервісу), створює адміністратора, проганяє колекцію Bruno (REST і JSON-RPC) і gRPC-сценарій через grpcurl.

## Структура

```
proto/
  auth.proto              контракт gRPC
  generate.py             генерація stubs (пакет auth_grpc)
user_service/
  app/
    grpc_server.py        AuthService, UserService, карта ролей METHOD_ROLES
    interceptors.py       RBACServerInterceptor
    serve.py              запуск gRPC-сервера і gunicorn в одному контейнері
    security.py           Argon2id, JWT, validate_token() для REST і gRPC
    auth.py, users.py     REST: /register, /login, /users, /user/<id>
  migrations/             схема БД users
  tests/
expense_service/
  app/
    user_client.py        gRPC-клієнт і AuthMetadataClientInterceptor
    security.py           автор запиту через ValidateToken, require_roles
    services.py           бізнес-логіка, спільна для REST і JSON-RPC
    jsonrpc.py            протокол JSON-RPC 2.0: single, batch, помилки
    rpc_methods.py        методи POST /rpc
    categories.py, accounts.py, records.py   REST
  migrations/             схема БД expenses
  tests/
bruno_collection/         REST, JSON-RPC, gRPC
scripts/grpc-smoke.sh     перевірка gRPC через grpcurl
docker-compose.yaml       2 сервіси + 2 БД, 3 мережі
```
