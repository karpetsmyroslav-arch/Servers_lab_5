def test_unknown_route_returns_json(client):
    response = client.get("/unknown")

    assert response.status_code == 404
    assert response.get_json()["error"] == "not_found"


def test_wrong_method_returns_json_and_allow_header(client):
    response = client.post("/healthz/live")

    assert response.status_code == 405
    assert response.get_json()["error"] == "method_not_allowed"
    assert "GET" in response.headers["Allow"]
