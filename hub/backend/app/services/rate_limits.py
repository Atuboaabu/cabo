from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import ApiError
from app.models import HubRateLimit
from app.security import digest_token
from app.utils import utcnow

from fastapi import status


def _consume(
    db: Session,
    *,
    scope: str,
    subject: str,
    limit: int,
    window_seconds: int,
) -> None:
    now = utcnow()
    subject_digest = digest_token(f"{scope}:{subject}")

    row = db.scalar(
        select(HubRateLimit).where(
            HubRateLimit.scope == scope,
            HubRateLimit.subject_digest == subject_digest,
        )
    )

    if row is None:
        db.add(
            HubRateLimit(
                scope=scope,
                subject_digest=subject_digest,
                window_started_at=now,
                attempt_count=1,
            )
        )
        return

    if (now - row.window_started_at).total_seconds() >= window_seconds:
        row.window_started_at = now
        row.attempt_count = 1
        return

    if row.attempt_count >= limit:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "RATE_LIMITED",
            "Too many requests, please try again later",
        )

    row.attempt_count += 1


def enforce_verification_limits(
    db: Session,
    settings: Settings,
    *,
    ip: str,
) -> None:
    _consume(
        db,
        scope="verification_ip",
        subject=ip or "unknown",
        limit=settings.verification_ip_limit,
        window_seconds=settings.verification_ip_window_seconds,
    )
    db.commit()


def enforce_login_limits(
    db: Session,
    settings: Settings,
    *,
    ip: str,
    normalized_email: str,
) -> None:
    _consume(
        db,
        scope="login_ip",
        subject=ip or "unknown",
        limit=settings.login_ip_limit,
        window_seconds=settings.login_ip_window_seconds,
    )
    _consume(
        db,
        scope="login_email",
        subject=normalized_email,
        limit=settings.login_email_limit,
        window_seconds=settings.login_email_window_seconds,
    )
    db.commit()
