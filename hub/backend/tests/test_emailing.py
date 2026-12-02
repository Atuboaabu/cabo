import json

import httpx
import pytest

from app.config import Settings
from app.services.emailing import (
    ConsoleEmailSender,
    EmailDeliveryError,
    ResendEmailSender,
    build_email_sender,
)

RESEND_URL = "https://api.resend.test/emails"
FROM_ADDRESS = "奥买噶桌游平台 <no-reply@example.com>"


def resend_settings(**overrides) -> Settings:
    values = {
        "database_url": "sqlite://",
        "email_sender": "resend",
        "resend_api_key": "re_test_key",
        "resend_from": FROM_ADDRESS,
        "resend_api_url": RESEND_URL,
    }
    values.update(overrides)
    return Settings(**values)


def make_sender(handler) -> ResendEmailSender:
    return ResendEmailSender(
        api_key="re_test_key",
        from_address=FROM_ADDRESS,
        api_url=RESEND_URL,
        timeout_seconds=5,
        transport=httpx.MockTransport(handler),
    )


def test_resend_sender_posts_expected_request():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return httpx.Response(200, json={"id": "em_test"})

    make_sender(handler).send_verification_code(
        email="alice@example.com",
        code="123456",
        purpose="registration",
    )

    request = captured["request"]
    assert request.method == "POST"
    assert str(request.url) == RESEND_URL
    assert request.headers["authorization"] == "Bearer re_test_key"
    assert request.headers["content-type"] == "application/json"

    payload = json.loads(request.content)
    assert payload["from"] == FROM_ADDRESS
    assert payload["to"] == ["alice@example.com"]
    assert payload["subject"] == "奥买噶桌游平台注册验证码"
    assert "123456" in payload["text"]


def test_resend_sender_raises_on_non_success(caplog):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"message": "invalid from"})

    with pytest.raises(EmailDeliveryError, match="HTTP 422"):
        make_sender(handler).send_verification_code(
            email="alice@example.com",
            code="123456",
            purpose="registration",
        )

    assert "re_test_key" not in caplog.text
    assert "alice@example.com" not in caplog.text


def test_resend_sender_wraps_transport_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down", request=request)

    with pytest.raises(EmailDeliveryError, match="request failed"):
        make_sender(handler).send_verification_code(
            email="alice@example.com",
            code="123456",
            purpose="registration",
        )


def test_build_email_sender_supports_console_and_resend():
    assert isinstance(
        build_email_sender(Settings(email_sender="console")), ConsoleEmailSender
    )
    assert isinstance(build_email_sender(resend_settings()), ResendEmailSender)
    assert isinstance(
        build_email_sender(resend_settings(email_sender="rsend")),
        ResendEmailSender,
    )


def test_build_resend_requires_api_key_and_from_address():
    with pytest.raises(RuntimeError, match="HUB_RESEND_API_KEY"):
        build_email_sender(resend_settings(resend_api_key=""))
    with pytest.raises(RuntimeError, match="HUB_RESEND_FROM"):
        build_email_sender(resend_settings(resend_from=""))


def test_build_resend_requires_http_url():
    with pytest.raises(RuntimeError, match="HUB_RESEND_API_URL"):
        build_email_sender(resend_settings(resend_api_url="api.resend.com/emails"))


def test_build_rejects_unknown_sender():
    with pytest.raises(ValueError, match="unsupported email sender"):
        build_email_sender(Settings(email_sender="smtp"))
