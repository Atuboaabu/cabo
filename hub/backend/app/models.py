import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Uuid,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.utils import utcnow


class HubUserAccount(Base):
    __tablename__ = "hub_user_accounts"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    display_name: Mapped[str] = mapped_column(String(40), nullable=False)
    normalized_display_name: Mapped[str] = mapped_column(
        String(40), nullable=False, unique=True, index=True
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    normalized_email: Mapped[str] = mapped_column(
        String(320), nullable=False, unique=True, index=True
    )
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(), nullable=False, default=utcnow
    )

    sessions: Mapped[list["HubAuthSession"]] = relationship(back_populates="user")


class HubAuthSession(Base):
    __tablename__ = "hub_auth_sessions"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hub_user_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_digest: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(), nullable=False, default=utcnow
    )
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(), nullable=False, default=utcnow
    )
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)

    user: Mapped[HubUserAccount] = relationship(back_populates="sessions")


class HubEmailVerificationCode(Base):
    __tablename__ = "hub_email_verification_codes"
    __table_args__ = (
        UniqueConstraint(
            "normalized_email",
            "purpose",
            name="uq_hub_verification_email_purpose",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    normalized_email: Mapped[str] = mapped_column(String(320), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    code_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(), nullable=False, default=utcnow
    )
    last_issued_at: Mapped[datetime] = mapped_column(
        DateTime(), nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)


class HubRateLimit(Base):
    __tablename__ = "hub_rate_limits"
    __table_args__ = (
        UniqueConstraint(
            "scope",
            "subject_digest",
            name="uq_hub_rate_limits_scope_subject_digest",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    scope: Mapped[str] = mapped_column(String(20), nullable=False)
    subject_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)


class HubGame(Base):
    __tablename__ = "hub_games"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    tagline: Mapped[str | None] = mapped_column(String(240), nullable=True)
    description: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    players: Mapped[str | None] = mapped_column(String(40), nullable=True)
    duration: Mapped[str | None] = mapped_column(String(40), nullable=True)
    difficulty: Mapped[str | None] = mapped_column(String(40), nullable=True)
    cover_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    launch_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    rules_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="soon")
    sort_order: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    allowed_return_origins: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    service_key_digest: Mapped[str | None] = mapped_column(
        String(64), nullable=True, unique=True, index=True
    )
    previous_service_key_digest: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    previous_service_key_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(), nullable=False, default=utcnow, onupdate=utcnow
    )
