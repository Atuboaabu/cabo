from fastapi import APIRouter, Request, Response, status

from app.config import Settings
from app.deps import DbDep, EmailSenderDep, OriginDep, SettingsDep
from app.errors import session_invalid
from app.models import HubUserAccount
from app.normalization import normalize_email
from app.schemas import (
    ContinueResponse,
    LoginRequest,
    LoginResponse,
    RegisterRequest,
    UserOut,
    VerificationCodeRequest,
)
from app.services import accounts, rate_limits, sessions, verification
from app.services.games import resolve_return_target
from app.utils import utcnow

router = APIRouter(prefix="/v1/auth", tags=["auth"])


def _user_out(user: HubUserAccount) -> UserOut:
    return UserOut(id=str(user.id), display_name=user.display_name)


def _require_cookie(request: Request, settings: Settings) -> str:
    token = request.cookies.get(settings.cookie_name)
    if not token:
        raise session_invalid()
    return token


def _set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        key=settings.cookie_name,
        value=token,
        max_age=settings.session_absolute_timeout_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
        domain=settings.cookie_domain,
    )


def _clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.cookie_name,
        path="/",
        samesite="lax",
        domain=settings.cookie_domain,
    )


@router.post(
    "/verification-codes",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[OriginDep],
)
def request_verification_code(
    payload: VerificationCodeRequest,
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    sender: EmailSenderDep,
) -> Response:
    rate_limits.enforce_verification_limits(
        db,
        settings,
        ip=request.client.host if request.client else "unknown",
    )

    display_email = str(payload.email_address).strip()
    verification.issue_registration_code(
        db,
        settings,
        sender,
        display_email=display_email,
        normalized_email=normalize_email(display_email),
    )
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post(
    "/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[OriginDep],
)
def register(
    payload: RegisterRequest,
    db: DbDep,
    settings: SettingsDep,
) -> UserOut:
    user = accounts.register_account(db, settings, payload)
    return _user_out(user)


@router.post(
    "/login",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[OriginDep],
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
) -> LoginResponse:
    normalized_email = normalize_email(str(payload.email))

    rate_limits.enforce_login_limits(
        db,
        settings,
        ip=request.client.host if request.client else "unknown",
        normalized_email=normalized_email,
    )

    user = accounts.authenticate_account(
        db, email=str(payload.email), password=payload.password
    )
    token = sessions.create_session(db, settings, user)
    _set_session_cookie(response, token, settings)

    return LoginResponse(user=_user_out(user))


@router.get("/me", response_model=UserOut)
def me(request: Request, db: DbDep, settings: SettingsDep) -> UserOut:
    token = _require_cookie(request, settings)
    _, user = sessions.resolve_session(db, settings, token)
    return _user_out(user)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[OriginDep],
)
def logout(
    request: Request,
    db: DbDep,
    settings: SettingsDep,
) -> Response:
    token = request.cookies.get(settings.cookie_name)
    if token:
        sessions.revoke_session(db, token)

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_session_cookie(response, settings)
    return response


@router.post(
    "/refresh",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[OriginDep],
)
def refresh(request: Request, db: DbDep, settings: SettingsDep) -> Response:
    token = _require_cookie(request, settings)
    sessions.resolve_session(db, settings, token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/continue", response_model=ContinueResponse)
def continue_to_game(
    request: Request,
    db: DbDep,
    settings: SettingsDep,
) -> ContinueResponse:
    token = _require_cookie(request, settings)
    sessions.resolve_session(db, settings, token)
    return ContinueResponse(
        redirect_to=resolve_return_target(
            db, settings, request.query_params.get("return_to")
        )
    )
