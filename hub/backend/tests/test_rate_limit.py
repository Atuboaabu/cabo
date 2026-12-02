from fastapi.testclient import TestClient

from conftest import (
    ORIGIN,
    CaptureEmailSender,
    headers,
    login,
    register,
)
from app.config import Settings
from app.main import create_app


def test_verification_code_rate_limited_by_ip(tmp_path):
    sender = CaptureEmailSender()
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'hub.db'}",
        allowed_origins=[ORIGIN],
        verification_resend_cooldown_seconds=0,
        verification_ip_limit=2,
    )
    app = create_app(settings, sender)

    with TestClient(app) as client:
        for email in ("first@example.com", "second@example.com"):
            response = client.post(
                "/v1/auth/verification-codes",
                json={"email_address": email, "purpose": "registration"},
                headers=headers(),
            )
            assert response.status_code == 202

        response = client.post(
            "/v1/auth/verification-codes",
            json={"email_address": "third@example.com", "purpose": "registration"},
            headers=headers(),
        )
        assert response.status_code == 429
        assert response.json()["code"] == "RATE_LIMITED"


def test_login_rate_limited_by_ip(tmp_path):
    sender = CaptureEmailSender()
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'hub.db'}",
        allowed_origins=[ORIGIN],
        verification_resend_cooldown_seconds=0,
        login_ip_limit=2,
        login_email_limit=100,
    )
    app = create_app(settings, sender)

    with TestClient(app) as client:
        register(client, sender, email="limited@example.com")

        assert login(client, email="limited@example.com").status_code == 200
        assert (
            login(client, email="limited@example.com", password="wrong").status_code
            == 401
        )

        response = login(
            client, email="limited@example.com", password="password123"
        )
        assert response.status_code == 429
        assert response.json()["code"] == "RATE_LIMITED"
