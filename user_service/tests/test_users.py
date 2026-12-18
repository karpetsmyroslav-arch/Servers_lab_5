import pytest

from tests.conftest import PASSWORD


def register(client, username):
    return client.post("/register", json={"username": username, "password": PASSWORD})


def test_only_admin_exists_by_default(admin):
    response = admin.get("/users")

    assert response.status_code == 200
    assert response.get_json() == [
        {"id": 1, "username": "admin", "name": "Admin", "role": "admin"}
    ]


def test_registered_user_is_listed(client, admin):
    created = register(client, "anna").get_json()

    assert admin.get("/user/2").get_json() == created
    assert admin.get("/users").get_json()[1] == created


def test_user_reads_own_profile(user):
    response = user.get(f"/user/{user.user_id}")

    assert response.status_code == 200
    assert response.get_json() == {
        "id": user.user_id,
        "username": "anna",
        "name": "Anna",
        "role": "user",
    }


def test_password_hash_is_never_returned(admin, user):
    for response in (admin.get("/users"), admin.get(f"/user/{user.user_id}")):
        assert "password" not in response.get_data(as_text=True)


def test_delete_user(admin, user):
    response = admin.delete(f"/user/{user.user_id}")

    assert response.status_code == 204
    assert response.data == b""
    assert admin.get(f"/user/{user.user_id}").status_code == 404


def test_deleted_user_can_register_again(client, admin, user):
    admin.delete(f"/user/{user.user_id}")

    response = register(client, "anna")

    assert response.status_code == 201
    # id не перевикористовується
    assert response.get_json()["id"] == user.user_id + 1


@pytest.mark.parametrize("method", ["get", "delete"])
def test_missing_user(admin, method):
    response = getattr(admin, method)("/user/42")

    assert response.status_code == 404
    assert response.get_json() == {
        "error": "not_found",
        "message": "User with id 42 not found",
    }


@pytest.mark.parametrize("user_id", ["0", "-1", "2147483648", "99999999999999999999"])
def test_user_id_out_of_range_is_not_found(admin, user_id):
    response = admin.get(f"/user/{user_id}")

    assert response.status_code == 404
    assert response.get_json()["error"] == "not_found"


def test_old_create_endpoint_is_gone(admin):
    """Користувачі з'являються лише через POST /register."""
    assert admin.post("/user", json={"name": "Anna"}).status_code == 404


@pytest.mark.parametrize("data", ["", "{not json"])
def test_malformed_json(client, data):
    response = client.post("/register", data=data, content_type="application/json")

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"
