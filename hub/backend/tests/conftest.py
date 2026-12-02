import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import Base
from app.main import create_app
from app.models import HubGame
from app.security import digest_service_key

ORIGIN = "http://localhost:4321"
GAME_ORIGIN = "http://localhost:5173"
TEST_SERVICE_KEY = "hubk_test_service_key"


class CaptureEmailSender:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    def send_verification_code(
        self, *, email: str, code: str, purpose: str
    ) -> None:
        self.sent.append({"email": email, "code": code, "purpose": purpose})

    def last_code(self, email: str) -> str:
        normalized = email.strip().casefold()
        for item in reversed(self.sent):
            if item["email"].strip().casefold() == normalized:
                return item["code"]
        raise AssertionError(f"no verification code captured for {email}")


@pytest.fixture
def email_sender() -> CaptureEmailSender:
    return CaptureEmailSender()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'hub.db'}",
        allowed_origins=[ORIGIN],
        default_return_url=f"{ORIGIN}/index.html",
        verification_hmac_key="test-verification-key",
        cookie_secure=False,
        verification_resend_cooldown_seconds=0,
    )


@pytest.fixture
def client(settings: Settings, email_sender: CaptureEmailSender):
    app = create_app(settings, email_sender)
    with TestClient(app) as test_client:
        yield test_client


def headers(**extra: str) -> dict[str, str]:
    return {"origin": ORIGIN, **extra}


def request_registration_code(
    client: TestClient, sender: CaptureEmailSender, email: str
) -> str:
    response = client.post(
        "/v1/auth/verification-codes",
        json={"email_address": email, "purpose": "registration"},
        headers=headers(),
    )
    assert response.status_code == 202, response.text
    return sender.last_code(email)


def register(
    client: TestClient,
    sender: CaptureEmailSender,
    *,
    email: str = "alice@example.com",
    display_name: str = "Alice",
    password: str = "password123",
) -> dict:
    code = request_registration_code(client, sender, email)
    response = client.post(
        "/v1/auth/register",
        json={
            "display_name": display_name,
            "email": email,
            "password": password,
            "verification_code": code,
        },
        headers=headers(),
    )
    assert response.status_code == 201, response.text
    return response.json()


def login(
    client: TestClient,
    *,
    email: str = "alice@example.com",
    password: str = "password123",
):
    return client.post(
        "/v1/auth/login",
        json={"email": email, "password": password},
        headers=headers(),
    )


def add_game(
    client: TestClient,
    *,
    slug: str = "cabo",
    status: str = "live",
    origins: list[str] | None = None,
    service_key: str = TEST_SERVICE_KEY,
    sort_order: int = 0,
) -> HubGame:
    Base.metadata.create_all(client.app.state.engine)
    db = client.app.state.session_factory()
    game = HubGame(
        slug=slug,
        title=slug.upper(),
        status=status,
        sort_order=sort_order,
        allowed_return_origins=list(origins or []),
        service_key_digest=digest_service_key(service_key),
    )
    db.add(game)
    db.commit()
    db.close()
    return game


def session_token(client: TestClient) -> str:
    token = client.cookies.get("hub_session_token")
    assert token, "expected a hub_session_token cookie"
    return token
