from typing import Annotated, Iterator

from fastapi import Depends, Request, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import ApiError
from app.services.emailing import EmailSender


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    db: Session = request.app.state.session_factory()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_email_sender(request: Request) -> EmailSender:
    return request.app.state.email_sender


def require_trusted_origin(request: Request) -> None:
    settings: Settings = request.app.state.settings
    origin = request.headers.get("origin")
    if origin not in settings.allowed_origins:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "UNTRUSTED_ORIGIN",
            "Untrusted request origin",
        )


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[Session, Depends(get_db)]
EmailSenderDep = Annotated[EmailSender, Depends(get_email_sender)]
OriginDep = Depends(require_trusted_origin)
