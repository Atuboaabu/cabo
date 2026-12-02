from datetime import timezone

from fastapi import APIRouter, Request, status

from app.deps import DbDep, SettingsDep
from app.errors import ApiError, session_invalid
from app.schemas import InternalVerifyResponse, SessionInfo, UserOut
from app.services import sessions
from app.services.games import find_game_by_service_key

router = APIRouter(prefix="/v1/internal", tags=["internal"])


def _service_unauthorized() -> ApiError:
    return ApiError(
        status.HTTP_401_UNAUTHORIZED,
        "SERVICE_UNAUTHORIZED",
        "Game service key is missing or invalid",
    )


@router.post("/sessions/verify", response_model=InternalVerifyResponse)
def verify_session(
    request: Request,
    db: DbDep,
    settings: SettingsDep,
) -> InternalVerifyResponse:
    authorization = request.headers.get("authorization", "")
    scheme, _, raw_key = authorization.partition(" ")
    if scheme.lower() != "bearer" or not raw_key.strip():
        raise _service_unauthorized()

    game = find_game_by_service_key(db, raw_key.strip())
    if game is None:
        raise _service_unauthorized()

    token = request.headers.get("x-hub-session-token")
    if not token:
        raise session_invalid()

    # Game-side verification must not prolong the hub session; only the hub
    # browser (me/refresh/continue) may touch the idle window.
    session, user = sessions.resolve_session(db, settings, token, touch=False)

    return InternalVerifyResponse(
        user=UserOut(id=str(user.id), display_name=user.display_name),
        session=SessionInfo(
            expires_at=session.idle_expires_at.replace(tzinfo=timezone.utc)
        ),
    )
