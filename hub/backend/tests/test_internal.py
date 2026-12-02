from datetime import timedelta

from sqlalchemy import select

from conftest import (
    TEST_SERVICE_KEY,
    add_game,
    headers,
    login,
    register,
    session_token,
)
from app.models import HubAuthSession, HubGame
from app.security import digest_service_key
from app.utils import utcnow

VERIFY_URL = "/v1/internal/sessions/verify"


def _verify(client, *, service_key: str, token: str | None):
    verify_headers = {"authorization": f"Bearer {service_key}"}
    if token is not None:
        verify_headers["x-hub-session-token"] = token
    return client.post(VERIFY_URL, headers=verify_headers)


def test_internal_verify_returns_identity(client, email_sender):
    add_game(client)
    data = register(client, email_sender)
    assert login(client).status_code == 200
    token = session_token(client)

    response = _verify(client, service_key=TEST_SERVICE_KEY, token=token)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["id"] == data["id"]
    assert body["user"]["display_name"] == "Alice"
    assert body["session"]["expires_at"]


def test_internal_verify_rejects_bad_service_key(client, email_sender):
    add_game(client)
    register(client, email_sender)
    login(client)
    token = session_token(client)

    response = _verify(client, service_key="hubk_wrong", token=token)
    assert response.status_code == 401
    assert response.json()["code"] == "SERVICE_UNAUTHORIZED"


def test_internal_verify_rejects_missing_credentials(client):
    add_game(client)

    response = client.post(VERIFY_URL)
    assert response.status_code == 401
    assert response.json()["code"] == "SERVICE_UNAUTHORIZED"

    response = _verify(client, service_key=TEST_SERVICE_KEY, token=None)
    assert response.status_code == 401
    assert response.json()["code"] == "SESSION_INVALID"


def test_internal_verify_rejects_revoked_session(client, email_sender):
    add_game(client)
    register(client, email_sender)
    login(client)
    token = session_token(client)

    assert client.post("/v1/auth/logout", headers=headers()).status_code == 204

    response = _verify(client, service_key=TEST_SERVICE_KEY, token=token)
    assert response.status_code == 401
    assert response.json()["code"] == "SESSION_INVALID"


def test_internal_verify_rejects_idle_expired_session(client, email_sender):
    add_game(client)
    register(client, email_sender)
    login(client)
    token = session_token(client)

    db = client.app.state.session_factory()
    session = db.scalar(select(HubAuthSession))
    session.idle_expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    db.close()

    response = _verify(client, service_key=TEST_SERVICE_KEY, token=token)
    assert response.status_code == 401
    assert response.json()["code"] == "SESSION_INVALID"


def test_internal_verify_does_not_extend_idle_window(client, email_sender):
    add_game(client)
    register(client, email_sender)
    login(client)
    token = session_token(client)

    db = client.app.state.session_factory()
    before = db.scalar(select(HubAuthSession)).idle_expires_at
    db.close()

    response = _verify(client, service_key=TEST_SERVICE_KEY, token=token)
    assert response.status_code == 200

    db = client.app.state.session_factory()
    after = db.scalar(select(HubAuthSession)).idle_expires_at
    db.close()
    assert after == before


def test_service_key_rotation_grace(client, email_sender):
    add_game(client, service_key="hubk_current")

    db = client.app.state.session_factory()
    game = db.scalar(select(HubGame))
    game.previous_service_key_digest = digest_service_key("hubk_previous")
    game.previous_service_key_expires_at = utcnow() + timedelta(hours=1)
    db.commit()
    db.close()

    register(client, email_sender)
    login(client)
    token = session_token(client)

    assert _verify(client, service_key="hubk_previous", token=token).status_code == 200
    assert _verify(client, service_key="hubk_unknown", token=token).status_code == 401

    db = client.app.state.session_factory()
    game = db.scalar(select(HubGame))
    game.previous_service_key_expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    db.close()

    response = _verify(client, service_key="hubk_previous", token=token)
    assert response.status_code == 401
    assert response.json()["code"] == "SERVICE_UNAUTHORIZED"


def test_refresh_extends_idle_window(client, email_sender):
    add_game(client)
    register(client, email_sender)
    login(client)
    token = session_token(client)

    db = client.app.state.session_factory()
    session = db.scalar(select(HubAuthSession))
    session.idle_expires_at = utcnow() + timedelta(seconds=5)
    db.commit()
    db.close()

    response = client.post("/v1/auth/refresh", headers=headers())
    assert response.status_code == 204

    db = client.app.state.session_factory()
    session = db.scalar(select(HubAuthSession))
    assert session.idle_expires_at > utcnow() + timedelta(seconds=1000)
    db.close()

    response = _verify(client, service_key=TEST_SERVICE_KEY, token=token)
    assert response.status_code == 200


def test_refresh_requires_session(client):
    response = client.post("/v1/auth/refresh", headers=headers())
    assert response.status_code == 401
    assert response.json()["code"] == "SESSION_INVALID"
