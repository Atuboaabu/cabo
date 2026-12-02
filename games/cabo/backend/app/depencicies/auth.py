from fastapi import Request, Depends
from typing import Annotated

from app.models import UserAccount
from app.services import auth
from app.exc import exceptions
from app.depencicies.session import SessionDep

def get_active_useraccount(
    session: SessionDep,
    request: Request
)->UserAccount:
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    return auth.get_authenticated_account(
        session,
        token
    )

ActiveUserDep = Annotated[UserAccount, Depends(get_active_useraccount)]
