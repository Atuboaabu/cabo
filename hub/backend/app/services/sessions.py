from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import session_invalid
from app.models import HubAuthSession, HubUserAccount
from app.security import digest_token, generate_session_token
from app.utils import utcnow


def create_session(
    db: Session, settings: Settings, user: HubUserAccount
) -> str:
    now = utcnow()
    token = generate_session_token()

    db.add(
        HubAuthSession(
            user_id=user.id,
            token_digest=digest_token(token),
            created_at=now,
            last_activity_at=now,
            idle_expires_at=now
            + timedelta(seconds=settings.session_idle_timeout_seconds),
            absolute_expires_at=now
            + timedelta(seconds=settings.session_absolute_timeout_seconds),
        )
    )
    db.commit()
    return token


def _find_session(db: Session, token: str) -> HubAuthSession | None:
    return db.scalar(
        select(HubAuthSession).where(
            HubAuthSession.token_digest == digest_token(token)
        )
    )


def _revoke(db: Session, session: HubAuthSession, now) -> None:
    session.revoked_at = now
    db.commit()


def resolve_session(
    db: Session,
    settings: Settings,
    token: str,
    *,
    touch: bool = True,
) -> tuple[HubAuthSession, HubUserAccount]:
    now = utcnow()
    session = _find_session(db, token)

    if session is None or session.revoked_at is not None:
        raise session_invalid()

    if session.absolute_expires_at <= now or session.idle_expires_at <= now:
        _revoke(db, session, now)
        raise session_invalid()

    if touch:
        session.last_activity_at = now
        session.idle_expires_at = now + timedelta(
            seconds=settings.session_idle_timeout_seconds
        )
        db.commit()

    user = db.get(HubUserAccount, session.user_id)
    if user is None:
        _revoke(db, session, now)
        raise session_invalid()

    return session, user


def revoke_session(db: Session, token: str) -> None:
    session = _find_session(db, token)
    if session is None or session.revoked_at is not None:
        return
    session.revoked_at = utcnow()
    db.commit()
