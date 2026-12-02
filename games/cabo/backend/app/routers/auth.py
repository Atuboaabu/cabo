from fastapi import APIRouter

from app.depencicies import ActiveUserDep
from app.schemas import UserAccountResponse

# Adaptation endpoint only: registration/login/logout belong to the Hub.
# The frontend uses this to discover the current Hub identity.
router = APIRouter(
    prefix="/auth",
    tags=["auth"]
)

@router.get(
    "/me",
    response_model=UserAccountResponse
)
def get_auth_me(
    user: ActiveUserDep
):
    return UserAccountResponse(
        id = user.id,
        username = user.username,
        created_at = user.created_at
    )
