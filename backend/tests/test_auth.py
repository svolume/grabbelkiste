import pytest
from conftest import CREDENTIALS
from fastapi.testclient import TestClient

from grabbelkiste.app import create_app


def test_setup_logs_in_and_works_only_once(anonymous):
    status = anonymous.get("/api/v1/auth/status").json()
    assert status["setup_required"] and not status["authenticated"]

    assert anonymous.post("/api/v1/auth/setup", json=CREDENTIALS).status_code == 204
    status = anonymous.get("/api/v1/auth/status").json()
    assert status == {
        "auth_enabled": True,
        "setup_required": False,
        "authenticated": True,
        "username": "admin",
    }

    again = anonymous.post(
        "/api/v1/auth/setup", json={"username": "intruder", "password": "password123"}
    )
    assert (again.status_code, again.json()["detail"]) == (409, "already_set_up")


def test_setup_rejects_short_password(anonymous):
    body = {"username": "admin", "password": "short"}
    assert anonymous.post("/api/v1/auth/setup", json=body).status_code == 422


def test_logout_invalidates_the_session_on_the_server(client):
    token = client.cookies["grabbelkiste_session"]
    assert client.post("/api/v1/auth/logout").status_code == 204
    client.cookies.clear()
    client.cookies.set("grabbelkiste_session", token)
    assert client.get("/api/v1/platforms").status_code == 401


def test_login(client):
    client.post("/api/v1/auth/logout")
    client.cookies.clear()
    for wrong in ({"password": "nope"}, {"username": "nobody"}):
        response = client.post("/api/v1/auth/login", json=CREDENTIALS | wrong)
        assert (response.status_code, response.json()["detail"]) == (401, "invalid_credentials")
    assert client.post("/api/v1/auth/login", json=CREDENTIALS).status_code == 204
    assert client.get("/api/v1/platforms").status_code == 200


@pytest.mark.parametrize("path", ["platforms", "root-folders", "filesystem"])
def test_endpoints_need_login(anonymous, path):
    assert anonymous.get(f"/api/v1/{path}").status_code == 401


def test_auth_can_be_disabled(settings):
    settings.auth_enabled = False
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/auth/status").json()["authenticated"]
        assert client.get("/api/v1/platforms").status_code == 200
