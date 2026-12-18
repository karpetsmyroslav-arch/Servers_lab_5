import pytest


def test_create_and_list_global_category(admin, user):
    assert user.get("/category").get_json() == []

    created = admin.post("/category/global", json={"name": "Продукти"})

    assert created.status_code == 201
    assert created.get_json() == {"id": 1, "name": "Продукти", "owner_id": None}
    # Глобальну категорію бачать усі
    listed = user.get("/category")
    assert listed.status_code == 200
    assert listed.get_json() == [created.get_json()]


def test_create_personal_category(user):
    created = user.post("/category", json={"name": " Хобі "})

    assert created.status_code == 201
    assert created.get_json() == {"id": 1, "name": "Хобі", "owner_id": user.user_id}
    assert user.get("/category").get_json() == [created.get_json()]


def test_admin_personal_category_belongs_to_admin(admin):
    created = admin.post("/category", json={"name": "Admin's"})

    assert created.get_json()["owner_id"] == admin.user_id


@pytest.mark.parametrize("path", ["/category", "/category/global"])
@pytest.mark.parametrize(
    "body",
    [{}, {"name": ""}, {"name": None}, {"name": ["Food"]}, {"name": "x" * 101}],
)
def test_create_category_with_invalid_body(admin, path, body):
    response = admin.post(path, json=body)

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"
    assert "name" in response.get_json()["errors"]


@pytest.mark.parametrize("path", ["/category", "/category/global"])
def test_owner_cannot_be_set_in_body(admin, path):
    response = admin.post(path, json={"name": "Food", "owner_id": 5})

    assert response.status_code == 400
    assert list(response.get_json()["errors"]) == ["owner_id"]


def test_admin_deletes_global_category(admin, user):
    admin.post("/category/global", json={"name": "Food"})

    assert admin.delete("/category/1").status_code == 204
    assert user.get("/category").get_json() == []

    response = admin.delete("/category/1")
    assert response.status_code == 404
    assert response.get_json()["error"] == "not_found"


def test_user_deletes_own_category(user):
    user.post("/category", json={"name": "Хобі"})

    assert user.delete("/category/1").status_code == 204
    assert user.get("/category").get_json() == []
    assert user.delete("/category/1").status_code == 404


def test_deleting_category_deletes_its_records(user):
    user.post("/category", json={"name": "Хобі"})
    user.post(f"/user/{user.user_id}/account/deposit", json={"amount": 10})
    user.post("/record", json={"category_id": 1, "amount": 5})

    user.delete("/category/1")

    assert user.get("/record/1").status_code == 404
