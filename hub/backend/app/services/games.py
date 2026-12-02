from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from fastapi import status

from app.config import Settings
from app.errors import ApiError
from app.models import HubGame
from app.security import digest_service_key
from app.utils import utcnow

PUBLIC_STATUSES = ("live", "soon")


def list_public_games(db: Session) -> list[HubGame]:
    return list(
        db.scalars(
            select(HubGame)
            .where(HubGame.status.in_(PUBLIC_STATUSES))
            .order_by(HubGame.sort_order, HubGame.title)
        )
    )


def find_game_by_service_key(db: Session, raw_key: str) -> HubGame | None:
    digest = digest_service_key(raw_key)
    return db.scalar(
        select(HubGame).where(
            or_(
                HubGame.service_key_digest == digest,
                and_(
                    HubGame.previous_service_key_digest == digest,
                    HubGame.previous_service_key_expires_at > utcnow(),
                ),
            )
        )
    )


def _normalize_origin(raw: str) -> str | None:
    try:
        parsed = urlsplit(raw.strip())
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return None
    if parsed.username or parsed.password:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def registered_return_origins(db: Session, settings: Settings) -> set[str]:
    origins = {
        origin
        for origin in (
            _normalize_origin(item) for item in settings.allowed_origins
        )
        if origin is not None
    }
    games = db.scalars(
        select(HubGame).where(HubGame.status.in_(PUBLIC_STATUSES))
    )
    for game in games:
        for item in game.allowed_return_origins or []:
            origin = _normalize_origin(item)
            if origin is not None:
                origins.add(origin)
    return origins


def resolve_return_target(
    db: Session, settings: Settings, raw_return_to: str | None
) -> str:
    if raw_return_to is None or raw_return_to.strip() == "":
        return settings.default_return_url

    raw_return_to = raw_return_to.strip()
    try:
        parsed = urlsplit(raw_return_to)
    except ValueError:
        parsed = None

    origin = _normalize_origin(raw_return_to) if parsed is not None else None
    if (
        parsed is None
        or origin is None
        or origin not in registered_return_origins(db, settings)
    ):
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "INVALID_RETURN_TARGET",
            "return_to is not an allowed origin",
        )

    return urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path or "/",
            parsed.query,
            parsed.fragment,
        )
    )
