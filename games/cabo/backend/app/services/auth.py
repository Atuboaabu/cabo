"""Hub-backed identity resolution.

The public entry point `get_authenticated_account(session, token)` keeps its
old signature, but `token` is now the Hub session cookie value. The local
account is provisioned on first sight of a Hub `user_id` and keyed by
`hub_user_id`; Hub `display_name` is the only source of the shown name.
"""
import unicodedata
from logging import getLogger

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.exc import exceptions
from app.models import UserAccount
from app.services import hub_identity

logger = getLogger(__name__)


def get_authenticated_account(
    session: Session,
    token: str
) -> UserAccount:
    try:
        identity = hub_identity.verify_session(token)
    except hub_identity.HubUnavailableError as exc:
        raise exceptions.HubUnavailableException() from exc

    if identity is None:
        raise exceptions.InvalidCookieException()

    return get_or_create_account(session, identity)


def get_or_create_account(
    session: Session,
    identity: hub_identity.HubIdentity
) -> UserAccount:
    account = _find_by_hub_user_id(session, identity.user_id)
    if account is not None:
        _sync_display_name(session, account, identity.display_name)
        return account

    try:
        account = UserAccount(
            hub_user_id=identity.user_id,
            username=identity.display_name.strip(),
            normalized_username=_normalize_display_name(identity.display_name),
        )
        session.add(account)
        session.commit()
    except IntegrityError:
        # Concurrent first requests race on the unique hub_user_id; the loser
        # re-reads the row the winner created.
        session.rollback()
        account = _find_by_hub_user_id(session, identity.user_id)
        if account is None:
            raise

    session.refresh(account)
    return account


def _find_by_hub_user_id(
    session: Session,
    hub_user_id
) -> UserAccount | None:
    return session.execute(
        select(UserAccount).where(UserAccount.hub_user_id == hub_user_id)
    ).scalar_one_or_none()


def _normalize_display_name(display_name: str) -> str:
    display = display_name.strip()
    if not display or len(display) > 100:
        raise exceptions.InvalidUsernameException(display_name)
    return unicodedata.normalize("NFC", display.casefold())


def _sync_display_name(
    session: Session,
    account: UserAccount,
    display_name: str
) -> None:
    display = display_name.strip()
    normalized = _normalize_display_name(display_name)
    if account.username == display and account.normalized_username == normalized:
        return

    try:
        account.username = display
        account.normalized_username = normalized
        session.commit()
    except IntegrityError:
        # A legacy unlinked account may still hold the same normalized name.
        session.rollback()
        logger.warning(
            "Hub display name conflicts with a local account; keeping existing name. hub_user_id=%s",
            account.hub_user_id,
        )
