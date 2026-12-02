from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import ApiError, invalid_verification_code
from app.models import HubEmailVerificationCode, HubUserAccount
from app.security import (
    compare_verification_code,
    digest_verification_code,
    generate_verification_code,
)
from app.services.emailing import EmailSender
from app.utils import seconds_from_now, utcnow

from fastapi import status

REGISTRATION_PURPOSE = "registration"


def _find_account(db: Session, normalized_email: str) -> HubUserAccount | None:
    return db.scalar(
        select(HubUserAccount).where(
            HubUserAccount.normalized_email == normalized_email
        )
    )


def issue_registration_code(
    db: Session,
    settings: Settings,
    sender: EmailSender,
    *,
    display_email: str,
    normalized_email: str,
) -> None:
    # Always answer 202 so the endpoint does not reveal whether an email is registered.
    if _find_account(db, normalized_email) is not None:
        return

    now = utcnow()
    row = db.scalar(
        select(HubEmailVerificationCode).where(
            HubEmailVerificationCode.normalized_email == normalized_email,
            HubEmailVerificationCode.purpose == REGISTRATION_PURPOSE,
        )
    )

    if (
        row is not None
        and (now - row.last_issued_at).total_seconds()
        < settings.verification_resend_cooldown_seconds
    ):
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "RATE_LIMITED",
            "Please wait before requesting another code",
        )

    code = generate_verification_code()
    code_digest = digest_verification_code(
        code=code,
        normalized_email=normalized_email,
        purpose=REGISTRATION_PURPOSE,
        key=settings.verification_hmac_key,
    )

    if row is None:
        row = HubEmailVerificationCode(
            normalized_email=normalized_email,
            purpose=REGISTRATION_PURPOSE,
            code_digest=code_digest,
            expires_at=seconds_from_now(settings.verification_code_ttl_seconds),
        )
        db.add(row)
    else:
        row.code_digest = code_digest
        row.attempt_count = 0
        row.consumed_at = None
        row.expires_at = seconds_from_now(settings.verification_code_ttl_seconds)

    row.created_at = now
    row.last_issued_at = now

    try:
        sender.send_verification_code(
            email=display_email, code=code, purpose=REGISTRATION_PURPOSE
        )
    except Exception:
        db.rollback()
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "EMAIL_SEND_ERROR",
            "Verification email could not be sent",
        ) from None

    db.commit()


def consume_registration_code(
    db: Session,
    settings: Settings,
    *,
    normalized_email: str,
    code: str,
) -> None:
    now = utcnow()
    row = db.scalar(
        select(HubEmailVerificationCode).where(
            HubEmailVerificationCode.normalized_email == normalized_email,
            HubEmailVerificationCode.purpose == REGISTRATION_PURPOSE,
        )
    )

    if (
        row is None
        or row.consumed_at is not None
        or row.expires_at <= now
        or row.attempt_count >= settings.verification_max_attempts
    ):
        raise invalid_verification_code()

    matches = compare_verification_code(
        code=code,
        stored_digest=row.code_digest,
        normalized_email=normalized_email,
        purpose=REGISTRATION_PURPOSE,
        key=settings.verification_hmac_key,
    )
    if not matches:
        row.attempt_count += 1
        db.commit()
        raise invalid_verification_code()

    row.consumed_at = now
