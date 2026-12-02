from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fastapi import status

from app.config import Settings
from app.errors import ApiError, invalid_credentials
from app.models import HubUserAccount
from app.normalization import normalize_display_name, normalize_email
from app.schemas import RegisterRequest
from app.security import (
    DUMMY_PASSWORD_HASH,
    hash_password,
    verify_password,
)
from app.services import verification


def find_user_by_email(db: Session, normalized_email: str) -> HubUserAccount | None:
    return db.scalar(
        select(HubUserAccount).where(
            HubUserAccount.normalized_email == normalized_email
        )
    )


def find_user_by_display_name(
    db: Session, normalized_display_name: str
) -> HubUserAccount | None:
    return db.scalar(
        select(HubUserAccount).where(
            HubUserAccount.normalized_display_name == normalized_display_name
        )
    )


def register_account(
    db: Session, settings: Settings, data: RegisterRequest
) -> HubUserAccount:
    display_email = str(data.email).strip()
    normalized_email = normalize_email(display_email)
    normalized_name = normalize_display_name(data.display_name)

    if find_user_by_email(db, normalized_email) is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "EMAIL_ALREADY_REGISTERED",
            "Email is already registered",
        )
    if find_user_by_display_name(db, normalized_name) is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "DISPLAY_NAME_TAKEN",
            "Display name is already taken",
        )

    verification.consume_registration_code(
        db,
        settings,
        normalized_email=normalized_email,
        code=data.verification_code,
    )

    user = HubUserAccount(
        display_name=data.display_name.strip(),
        normalized_display_name=normalized_name,
        email=display_email,
        normalized_email=normalized_email,
        hashed_password=hash_password(data.password),
    )
    db.add(user)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if find_user_by_email(db, normalized_email) is not None:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "EMAIL_ALREADY_REGISTERED",
                "Email is already registered",
            ) from None
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "DISPLAY_NAME_TAKEN",
            "Display name is already taken",
        ) from None

    return user


def authenticate_account(db: Session, *, email: str, password: str) -> HubUserAccount:
    normalized_email = normalize_email(email)
    user = find_user_by_email(db, normalized_email)

    if user is None:
        verify_password(password, DUMMY_PASSWORD_HASH)
        raise invalid_credentials()

    if not verify_password(password, user.hashed_password):
        raise invalid_credentials()

    return user
