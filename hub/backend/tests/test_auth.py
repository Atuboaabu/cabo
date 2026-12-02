from fastapi.testclient import TestClient

from conftest import (
    ORIGIN,
    CaptureEmailSender,
    headers,
    login,
    register,
    request_registration_code,
)
from app.config import Settings
from app.main import create_app


class FailingEmailSender:
    def send_verification_code(self, *, email: str, code: str, purpose: str) -> None:
        raise RuntimeError("smtp down")


def test_register_login_me_logout_cycle(client, email_sender: CaptureEmailSender):
    data = register(client, email_sender)

    assert data["display_name"] == "Alice"
    assert data["id"]

    me = client.get("/v1/auth/me")
    assert me.status_code == 401
    assert me.json()["code"] == "SESSION_INVALID"

    response = login(client)
    assert response.status_code == 200, response.text
    assert response.json()["user"]["id"] == data["id"]

    set_cookie = response.headers["set-cookie"].lower()
    assert "hub_session_token=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "path=/" in set_cookie

    me = client.get("/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["id"] == data["id"]

    logout = client.post("/v1/auth/logout", headers=headers())
    assert logout.status_code == 204

    me = client.get("/v1/auth/me")
    assert me.status_code == 401
    assert me.json()["code"] == "SESSION_INVALID"


def test_register_does_not_create_session(client, email_sender: CaptureEmailSender):
    data = register(client, email_sender)
    assert data["id"]
    assert client.get("/v1/auth/me").status_code == 401


def test_register_normalizes_email_and_name(
    client, email_sender: CaptureEmailSender
):
    register(client, email_sender, email="Alice@Example.COM", display_name="Alice")

    response = login(client, email="  alice@example.com ")
    assert response.status_code == 200

    duplicate_name = request_registration_code(
        client, email_sender, "other@example.com"
    )
    response = client.post(
        "/v1/auth/register",
        json={
            "display_name": "alice",
            "email": "other@example.com",
            "password": "password123",
            "verification_code": duplicate_name,
        },
        headers=headers(),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "DISPLAY_NAME_TAKEN"


def test_duplicate_email_rejected_without_consuming_code(
    client, email_sender: CaptureEmailSender
):
    register(client, email_sender, email="alice@example.com", display_name="Alice")

    response = client.post(
        "/v1/auth/register",
        json={
            "display_name": "Alice2",
            "email": "ALICE@example.com",
            "password": "password123",
            "verification_code": "123456",
        },
        headers=headers(),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "EMAIL_ALREADY_REGISTERED"


def test_duplicate_name_does_not_consume_code(client, email_sender: CaptureEmailSender):
    register(client, email_sender, email="alice@example.com", display_name="Alice")

    code = request_registration_code(client, email_sender, "bob@example.com")

    response = client.post(
        "/v1/auth/register",
        json={
            "display_name": "Alice",
            "email": "bob@example.com",
            "password": "password123",
            "verification_code": code,
        },
        headers=headers(),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "DISPLAY_NAME_TAKEN"

    response = client.post(
        "/v1/auth/register",
        json={
            "display_name": "Bob",
            "email": "bob@example.com",
            "password": "password123",
            "verification_code": code,
        },
        headers=headers(),
    )
    assert response.status_code == 201, response.text


def test_wrong_verification_code_rejected(client, email_sender: CaptureEmailSender):
    code = request_registration_code(client, email_sender, "alice@example.com")
    wrong = "000000" if code != "000000" else "111111"

    response = client.post(
        "/v1/auth/register",
        json={
            "display_name": "Alice",
            "email": "alice@example.com",
            "password": "password123",
            "verification_code": wrong,
        },
        headers=headers(),
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_VERIFICATION_CODE"


def test_verification_code_attempt_limit(client, email_sender: CaptureEmailSender):
    code = request_registration_code(client, email_sender, "alice@example.com")
    wrong = "000000" if code != "000000" else "111111"

    for _ in range(5):
        response = client.post(
            "/v1/auth/register",
            json={
                "display_name": "Alice",
                "email": "alice@example.com",
                "password": "password123",
                "verification_code": wrong,
            },
            headers=headers(),
        )
        assert response.status_code == 400

    response = client.post(
        "/v1/auth/register",
        json={
            "display_name": "Alice",
            "email": "alice@example.com",
            "password": "password123",
            "verification_code": code,
        },
        headers=headers(),
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_VERIFICATION_CODE"


def test_unified_invalid_credentials(client, email_sender: CaptureEmailSender):
    register(client, email_sender)

    unknown = login(client, email="nobody@example.com")
    assert unknown.status_code == 401
    assert unknown.json()["code"] == "INVALID_CREDENTIALS"

    wrong_password = login(client, password="wrong-password")
    assert wrong_password.status_code == 401
    assert wrong_password.json()["code"] == "INVALID_CREDENTIALS"
    assert wrong_password.json() == unknown.json()


def test_untrusted_origin_rejected(client):
    response = client.post(
        "/v1/auth/login",
        json={"email": "alice@example.com", "password": "password123"},
        headers={"origin": "https://evil.example.com"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "UNTRUSTED_ORIGIN"

    response = client.post(
        "/v1/auth/verification-codes",
        json={"email_address": "alice@example.com", "purpose": "registration"},
    )
    assert response.status_code == 403


def test_validation_errors_are_generic(client):
    response = client.post(
        "/v1/auth/register",
        json={
            "display_name": "Alice",
            "email": "not-an-email",
            "password": "password123",
            "verification_code": "123456",
        },
        headers=headers(),
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"

    response = client.post(
        "/v1/auth/register",
        json={
            "display_name": "A",
            "email": "alice@example.com",
            "password": "password123",
            "verification_code": "123456",
        },
        headers=headers(),
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


def test_verification_code_not_sent_for_registered_email(
    client, email_sender: CaptureEmailSender
):
    register(client, email_sender)
    sent_before = len(email_sender.sent)

    response = client.post(
        "/v1/auth/verification-codes",
        json={"email_address": "alice@example.com", "purpose": "registration"},
        headers=headers(),
    )
    assert response.status_code == 202
    assert len(email_sender.sent) == sent_before


def test_email_send_failure_returns_503(tmp_path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'hub.db'}",
        allowed_origins=[ORIGIN],
        verification_resend_cooldown_seconds=0,
    )
    app = create_app(settings, FailingEmailSender())

    with TestClient(app) as client:
        response = client.post(
            "/v1/auth/verification-codes",
            json={"email_address": "alice@example.com", "purpose": "registration"},
            headers=headers(),
        )
        assert response.status_code == 503
        assert response.json()["code"] == "EMAIL_SEND_ERROR"


def test_verification_code_resend_cooldown(client, email_sender: CaptureEmailSender):
    client.app.state.settings.verification_resend_cooldown_seconds = 60
    request_registration_code(client, email_sender, "cooldown@example.com")

    response = client.post(
        "/v1/auth/verification-codes",
        json={"email_address": "cooldown@example.com", "purpose": "registration"},
        headers=headers(),
    )
    assert response.status_code == 429
    assert response.json()["code"] == "RATE_LIMITED"
