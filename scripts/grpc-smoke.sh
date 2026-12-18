#!/bin/sh
# Наскрізна перевірка gRPC API User Service через grpcurl.
#
# Bruno CLI gRPC-запити не виконує, тому той самий сценарій, що й папка
# bruno_collection/grpc, тут перевіряється grpcurl (з Docker-образу) проти
# запущеного docker compose. Потрібні curl, jq і створений адміністратор.
#
#   ADMIN_PASSWORD=... sh scripts/grpc-smoke.sh
set -eu

USER_URL=${USER_URL:-http://localhost:8081}
GRPC_TARGET=${GRPC_TARGET:-localhost:50051}
ADMIN_USERNAME=${ADMIN_USERNAME:-admin}
ADMIN_PASSWORD=${ADMIN_PASSWORD:?Set ADMIN_PASSWORD}
PROTO_DIR=${PROTO_DIR:-$(cd "$(dirname "$0")/../proto" && pwd)}

grpc() {
    docker run --rm --network host -v "$PROTO_DIR:/proto:ro" \
        fullstorydev/grpcurl:v1.9.3 -plaintext -import-path /proto -proto auth.proto \
        "$@"
}

check() {
    name=$1
    shift
    if "$@"; then
        echo "ok    $name"
    else
        echo "FAIL  $name"
        exit 1
    fi
}

login() {
    curl --fail --silent --show-error -X POST "$USER_URL/login" \
        -H 'Content-Type: application/json' \
        -d "{\"username\": \"$1\", \"password\": \"$2\"}" | jq -r .access_token
}

# Користувач для перевірки: реєстрація і вхід
suffix=$(date +%s)
password=grpc-smoke-password
user_id=$(curl --fail --silent --show-error -X POST "$USER_URL/register" \
    -H 'Content-Type: application/json' \
    -d "{\"username\": \"grpc-$suffix\", \"password\": \"$password\"}" | jq .id)
user_token=$(login "grpc-$suffix" "$password")
admin_token=$(login "$ADMIN_USERNAME" "$ADMIN_PASSWORD")

out=$(grpc -d "{\"token\": \"$user_token\"}" "$GRPC_TARGET" auth.AuthService/ValidateToken)
check "ValidateToken: valid token -> is_valid, id, roles" \
    test "$(echo "$out" | jq -c '[.isValid, .userId, .roles]')" = "[true,\"$user_id\",[\"user\"]]"

out=$(grpc -d '{"token": "not.a.jwt"}' "$GRPC_TARGET" auth.AuthService/ValidateToken)
check "ValidateToken: invalid token -> is_valid=false with reason" \
    test "$(echo "$out" | jq '(.isValid // false) == false and
        (.message | startswith("Invalid access token"))')" = true

out=$(grpc -H "authorization: Bearer $user_token" -d "{\"user_id\": $user_id}" \
    "$GRPC_TARGET" auth.UserService/ValidateUser)
check "ValidateUser: own id -> exists" \
    test "$(echo "$out" | jq -c '[.exists, .role]')" = '[true,"user"]'

out=$(grpc -H "authorization: Bearer $user_token" -d '{"user_id": 1}' \
    "$GRPC_TARGET" auth.UserService/ValidateUser)
check "ValidateUser: foreign id -> not exists" \
    test "$(echo "$out" | jq '.exists // false')" = false

out=$(grpc -H "authorization: Bearer $admin_token" -d "{\"user_id\": $user_id}" \
    "$GRPC_TARGET" auth.UserService/GetUser)
check "GetUser: admin sees any user" \
    test "$(echo "$out" | jq -c '[.exists, .role]')" = '[true,"user"]'

out=$(grpc -d '{"user_id": 1}' "$GRPC_TARGET" auth.UserService/GetUser 2>&1 || true)
check "GetUser without token -> UNAUTHENTICATED" \
    sh -c 'echo "$1" | grep -q "Code: Unauthenticated"' _ "$out"

out=$(grpc -H "authorization: Bearer not.a.jwt" -d '{"user_id": 1}' \
    "$GRPC_TARGET" auth.UserService/GetUser 2>&1 || true)
check "GetUser with invalid token -> UNAUTHENTICATED" \
    sh -c 'echo "$1" | grep -q "Code: Unauthenticated"' _ "$out"

# Аудитор лише читає: RBAC-перехоплювач не пускає його до ValidateUser
curl --fail --silent --show-error -X PATCH "$USER_URL/user/$user_id/role" \
    -H "Authorization: Bearer $admin_token" -H 'Content-Type: application/json' \
    -d '{"role": "auditor"}' > /dev/null
auditor_token=$(login "grpc-$suffix" "$password")
out=$(grpc -H "authorization: Bearer $auditor_token" -d "{\"user_id\": $user_id}" \
    "$GRPC_TARGET" auth.UserService/ValidateUser 2>&1 || true)
check "ValidateUser as auditor -> PERMISSION_DENIED" \
    sh -c 'echo "$1" | grep -q "Code: PermissionDenied"' _ "$out"

out=$(grpc -d "{\"token\": \"$user_token\"}" "$GRPC_TARGET" auth.AuthService/ValidateToken)
check "ValidateToken: token issued before role change is no longer valid" \
    test "$(echo "$out" | jq '.isValid // false')" = false

curl --fail --silent --show-error -X DELETE "$USER_URL/user/$user_id" \
    -H "Authorization: Bearer $admin_token"
echo "All gRPC checks passed"
