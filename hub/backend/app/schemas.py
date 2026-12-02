from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.normalization import validate_display_name, validate_password


class VerificationCodeRequest(BaseModel):
    email_address: EmailStr
    purpose: Literal["registration"] = "registration"


class RegisterRequest(BaseModel):
    display_name: str
    email: EmailStr
    password: str
    verification_code: str = Field(pattern=r"^\d{6}$")

    @field_validator("display_name")
    @classmethod
    def check_display_name(cls, value: str) -> str:
        return validate_display_name(value)

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return validate_password(value)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: str
    display_name: str


class LoginResponse(BaseModel):
    user: UserOut


class ContinueResponse(BaseModel):
    redirect_to: str


class SessionInfo(BaseModel):
    expires_at: datetime


class InternalVerifyResponse(BaseModel):
    user: UserOut
    session: SessionInfo


class GameOut(BaseModel):
    slug: str
    title: str
    tagline: str | None
    description: str | None
    players: str | None
    duration: str | None
    difficulty: str | None
    cover_url: str | None
    launch_url: str | None
    rules_url: str | None
    status: str
