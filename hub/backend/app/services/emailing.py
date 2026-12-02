import logging
from typing import Protocol

import httpx

from app.config import Settings

logger = logging.getLogger("hub.email")


class EmailDeliveryError(RuntimeError):
    """Raised when an email provider rejects or cannot accept a message."""


class EmailSender(Protocol):
    def send_verification_code(
        self, *, email: str, code: str, purpose: str
    ) -> None: ...


class ConsoleEmailSender:
    """Development sender: prints the code to the server console."""

    def send_verification_code(
        self, *, email: str, code: str, purpose: str
    ) -> None:
        logger.warning(
            "verification code for %s (purpose=%s): %s", email, purpose, code
        )


class ResendEmailSender:
    def __init__(
        self,
        *,
        api_key: str,
        from_address: str,
        api_url: str,
        timeout_seconds: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._from_address = from_address
        self._api_url = api_url
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    def send_verification_code(
        self, *, email: str, code: str, purpose: str
    ) -> None:
        payload = {
            "from": self._from_address,
            "to": [email],
            "subject": "奥买噶桌游平台注册验证码",
            "text": (
                f"你的奥买噶桌游平台注册验证码是：{code}\n\n"
                "请在有效期内完成验证。如非本人操作，请忽略此邮件。"
            ),
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        try:
            with httpx.Client(
                timeout=self._timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.post(self._api_url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            logger.warning("resend request failed: %s", type(exc).__name__)
            raise EmailDeliveryError("resend request failed") from exc

        if not response.is_success:
            logger.warning("resend rejected email: HTTP %s", response.status_code)
            raise EmailDeliveryError(
                f"resend returned HTTP {response.status_code}"
            )


def build_email_sender(settings: Settings) -> EmailSender:
    name = settings.email_sender.strip().lower()
    if name == "console":
        return ConsoleEmailSender()

    if name in {"resend", "rsend"}:
        api_key = settings.resend_api_key.strip()
        from_address = settings.resend_from.strip()
        if not api_key:
            raise RuntimeError(
                "HUB_RESEND_API_KEY is required when HUB_EMAIL_SENDER=resend"
            )
        if not from_address:
            raise RuntimeError(
                "HUB_RESEND_FROM is required when HUB_EMAIL_SENDER=resend"
            )

        api_url = settings.resend_api_url.strip()
        if not api_url.startswith(("https://", "http://")):
            raise RuntimeError("HUB_RESEND_API_URL must be an HTTP(S) URL")

        return ResendEmailSender(
            api_key=api_key,
            from_address=from_address,
            api_url=api_url,
            timeout_seconds=settings.resend_timeout_seconds,
        )

    raise ValueError(f"unsupported email sender: {name}")

