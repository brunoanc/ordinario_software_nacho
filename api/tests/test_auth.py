from time import time
from uuid import uuid4

from firebase_admin import auth


def test_register_login_and_identify_account(client, monkeypatch):
    credentials = {"email": f"test-{uuid4().hex}@example.com", "password": "NachoLocal-42"}

    registration = client.post("/auth/register", json=credentials)
    assert registration.status_code == 201, registration.status_code
    account = registration.json()
    assert set(account) == {"uid", "email"}
    assert account["email"] == credentials["email"]
    assert client.post("/auth/register", json=credentials).status_code == 409

    wrong_password = client.post("/auth/login", json={**credentials, "password": "Wrong-42"})
    assert wrong_password.status_code == 401

    login = client.post("/auth/login", json=credentials)
    assert login.status_code == 200, login.status_code
    session = login.json()
    assert set(session) == {"access_token", "token_type", "expires_in"}
    assert session["token_type"] == "bearer"
    assert session["expires_in"] > 0
    assert login.headers["cache-control"] == "no-store"

    headers = {"Authorization": "Bearer " + session["access_token"]}
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json() == account
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer invalid"}).status_code == 401

    future = time() + session["expires_in"] + 1
    with monkeypatch.context() as clock:
        clock.setattr("api.auth.time", lambda: future)
        assert client.get("/auth/me", headers=headers).status_code == 401

    auth.update_user(account["uid"], disabled=True, app=client.app.state.firebase.app)
    assert client.get("/auth/me", headers=headers).status_code == 401


def test_validation_hides_submitted_password(client):
    password = "secret-in-invalid-request"
    response = client.post("/auth/login", json={"email": "invalid", "password": [password]})
    assert response.status_code == 422
    assert password not in response.text


def test_logout_revokes_sessions_for_only_the_authenticated_account(client):
    credentials = {"email": f"logout-{uuid4().hex}@example.com", "password": "NachoLocal-42"}
    other_credentials = {**credentials, "email": f"other-{uuid4().hex}@example.com"}
    assert client.post("/auth/register", json=credentials).status_code == 201
    assert client.post("/auth/register", json=other_credentials).status_code == 201

    headers = []
    for login_data in (credentials, other_credentials, credentials):
        login = client.post("/auth/login", json=login_data)
        assert login.status_code == 200
        headers.append({"Authorization": "Bearer " + login.json()["access_token"]})

    first, other, second = headers
    assert client.post("/auth/logout").status_code == 401
    logout = client.post("/auth/logout", headers=second)
    assert logout.status_code == 204
    assert logout.content == b""
    assert client.get("/auth/me", headers=first).status_code == 401
    assert client.get("/auth/me", headers=second).status_code == 401
    assert client.get("/auth/me", headers=other).status_code == 200

    login = client.post("/auth/login", json=credentials)
    assert login.status_code == 200
    signed_in = {"Authorization": "Bearer " + login.json()["access_token"]}
    assert client.get("/auth/me", headers=signed_in).status_code == 200


def test_health_is_public(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
