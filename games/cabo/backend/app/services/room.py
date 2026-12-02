import secrets
from dataclasses import dataclass
from typing import Callable, TypeVar
from uuid import UUID
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy import select, func, update
from datetime import datetime, timezone

from app.models import (UserAccount, Room, RoomMember, GameSession,
                        GameRound, GameTurn, GameTurnAbility)
from app.schemas import (ROOM_CODE_ALPHABET, RoomMemberView, RoomView,
                         RoomResponse, RoomReadyResponse)
from app.exc import exceptions
from app.services import auth
from app.database import engine
from app.config import settings

ACTIVE_GAME_ROUND_STATES = ("RoundIntermission", "InitialReveal", "Playing",
                            "FinalTurns", "Settling")

def generate_room_code() -> str:
    return "".join(
        secrets.choice(ROOM_CODE_ALPHABET)
        for _ in range(6)
    )

def create_room(
    session: Session,
    user_account: UserAccount
)-> Room:
    try:
        for _  in range(5):
            room_code = generate_room_code()
            statement = (
                insert(Room).values(
                    room_code = room_code,
                    host_account_id = user_account.id,
                    state = "Lobby",
                ).on_conflict_do_nothing(
                    index_elements=[Room.room_code],
                ).returning(
                    Room.id
                )
            )
            room_id = session.execute(
                statement
            ).scalar_one_or_none()
            if room_id is not None:
                break
        if room_id is None:
            raise exceptions.RoomCodeAllocationFailedException()

        now = datetime.now(timezone.utc)
        room_member = RoomMember(
            room_id = room_id,
            account_id = user_account.id,
            seat_index = 0,
            is_ready = False,
            joined_at = now,
        )
        session.add(room_member)
        session.flush()
        session.commit()

        room = session.get(Room, room_id)
        assert room is not None

        return room
    except IntegrityError as exc:
        session.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":
            constraint_name = exc.orig.diag.constraint_name

            if constraint_name == "uq_room_members_active_account":
                raise exceptions.AccountAlreadyInRoomException() from exc
        raise
    except Exception:
        session.rollback()
        raise

def join_room(
    session: Session,
    user_account: UserAccount,
    room_code: str
)->Room:
    try:
        statement = (
            select(Room).where(
                Room.room_code == room_code,
            ).with_for_update()
        )

        room = session.execute(
            statement
        ).scalar_one_or_none()

        if room is None:
            raise exceptions.RoomNotExistException()
        
        if room.state != "Lobby":
            raise exceptions.RoomStateNotLobbyException()
        
        used_seat_indexs = session.execute(
            select(RoomMember.seat_index).where(
                RoomMember.room_id == room.id,
                RoomMember.left_at.is_(None)
            )
        ).scalars().all()

        if len(used_seat_indexs) >= 4:
            raise exceptions.RoomIsFullException()
        
        for index in [0,1,2,3]:
            if index not in used_seat_indexs:
                seat_index = index
                break
        
        room_member = RoomMember(
            room_id = room.id,
            account_id = user_account.id,
            seat_index = seat_index,
            is_ready = False,
            joined_at = func.now()
        )

        session.add(room_member)
        session.commit()
        return room
    except IntegrityError as exc:
        session.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":
            constraint_name = exc.orig.diag.constraint_name

            if constraint_name == "uq_room_members_active_account":
                raise exceptions.AccountAlreadyInRoomException() from exc
        raise
    except Exception:
        session.rollback()
        raise

def execute_join_room(
    token: str,
    room_code: str
)->RoomResponse:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )
        
        room_info = join_room(
            session,
            user,
            room_code
        )

        return RoomResponse(
            id=room_info.id,
            room_code=room_info.room_code,
            host_account_id=room_info.host_account_id,
            state=room_info.state
        )

def set_room_member_ready(
    session: Session,
    user_account: UserAccount,
    room_id: UUID,
    ready: bool
)->RoomMember:
    try:
        room = session.execute(
            select(Room).where(
                Room.id == room_id
            ).with_for_update()
        ).scalar_one_or_none()

        if room is None:
            raise exceptions.RoomNotExistException()
            
        if room.state != "Lobby":
            raise exceptions.RoomStateNotLobbyException()
        
        if user_account.id == room.host_account_id:
            raise exceptions.InvalidRequestException()

        room_member = session.execute(
            select(RoomMember).where(
                RoomMember.room_id == room.id,
                RoomMember.account_id == user_account.id,
                RoomMember.left_at.is_(None)
            )
        ).scalar_one_or_none()

        if room_member is None:
            raise exceptions.RequesterWrongException()
        
        room_member.is_ready = ready
        session.commit()
        session.refresh(room_member)
        return room_member
    except Exception:
        session.rollback()
        raise

def execute_set_room_member_ready(
    token: str,
    room_id: UUID,
    ready: bool
)->RoomReadyResponse:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        room_member = set_room_member_ready(
            session,
            user,
            room_id,
            ready
        )

        return RoomReadyResponse(
            account_id=room_member.account_id,
            is_ready=room_member.is_ready
        )

def _close_room(
    session: Session,
    room: Room
)->None:
    session.execute(
        update(RoomMember).where(
            RoomMember.room_id == room.id,
            RoomMember.left_at.is_(None)
        ).values(
            left_at = func.now()
        )
    )
    room.state = "Closed"


def _reset_non_host_ready(
    session: Session,
    room: Room
)->None:
    session.execute(
        update(RoomMember).where(
            RoomMember.room_id == room.id,
            RoomMember.left_at.is_(None),
            RoomMember.account_id != room.host_account_id,
        ).values(
            is_ready=False
        )
    )


# Callers hold the Room lock first; settlement locks GameSession before Room,
# so racing a final settlement is resolved by PostgreSQL deadlock detection.
def _abort_active_game(
    session: Session,
    room: Room
)->tuple[UUID, int]:
    game_session = session.execute(
        select(GameSession).where(
            GameSession.room_id == room.id,
            GameSession.state == "Playing",
        ).with_for_update()
    ).scalar_one_or_none()
    if game_session is None:
        raise exceptions.InvalidGameStateException()

    now = datetime.now(timezone.utc)

    active_turn = session.execute(
        select(GameTurn).where(
            GameTurn.game_session_id == game_session.id,
            GameTurn.ended_at.is_(None),
        ).with_for_update()
    ).scalar_one_or_none()
    if active_turn is not None:
        session.execute(
            update(GameTurnAbility).where(
                GameTurnAbility.game_turn_id == active_turn.id,
                GameTurnAbility.ended_at.is_(None),
            ).values(
                ended_at=now
            )
        )
        active_turn.state = "Aborted"
        active_turn.ended_at = now

    active_rounds = session.execute(
        select(GameRound).where(
            GameRound.game_session_id == game_session.id,
            GameRound.state.in_(
                ("RoundIntermission", "InitialReveal", "Playing",
                 "FinalTurns", "Settling")
            ),
        ).with_for_update()
    ).scalars().all()
    for game_round in active_rounds:
        game_round.state = "Aborted"
        game_round.ended_at = now
        game_round.ready_deadline_at = None

    game_session.state = "Aborted"
    game_session.ended_at = now
    game_session.state_revision += 1
    return game_session.id, game_session.state_revision

def leave_room(
    session: Session,
    user_account: UserAccount,
    room_id: UUID,
)->bool:
    try:
        room = session.execute(
            select(Room).where(
                Room.id == room_id
            ).with_for_update()
        ).scalar_one_or_none()

        if room is None:
            raise exceptions.RoomNotExistException()
            
        if room.state != "Lobby":
            raise exceptions.RoomStateNotLobbyException()

        room_member = session.execute(
            select(RoomMember).where(
                RoomMember.room_id == room.id,
                RoomMember.account_id == user_account.id,
                RoomMember.left_at.is_(None)
            )
        ).scalar_one_or_none()
        if room_member is None:
            raise exceptions.RequesterWrongException()

        room_closed = False
        if user_account.id == room.host_account_id:
            successor = session.execute(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.left_at.is_(None),
                    RoomMember.account_id != room.host_account_id,
                ).order_by(
                    RoomMember.joined_at,
                    RoomMember.seat_index,
                ).limit(1).with_for_update()
            ).scalar_one_or_none()

            if successor is None:
                _close_room(session, room)
                room_closed = True
            else:
                room.host_account_id = successor.account_id
        if not room_closed:
            session.execute(
                update(RoomMember).where(
                    RoomMember.id == room_member.id,
                ).values(
                    left_at = func.now()
                )
            )

        session.commit()
        return room_closed
    except Exception:
        session.rollback()
        raise

def execute_leave_room(
    token: str,
    room_id: UUID,
)->tuple[UUID, bool]:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        room_closed = leave_room(
            session,
            user,
            room_id
        )

        return user.id, room_closed

def kick_room_member(
    session: Session,
    host_user: UserAccount,
    room_id: UUID,
    target_account_id: UUID
)->tuple[UUID, int] | None:
    try:
        room = session.execute(
            select(Room).where(
                Room.id == room_id
            ).with_for_update()
        ).scalar_one_or_none()

        if room is None:
            raise exceptions.RoomNotExistException()

        if room.state not in ("Lobby", "Playing"):
            raise exceptions.RoomStateNotLobbyException()

        host_member = session.execute(
            select(RoomMember).where(
                RoomMember.room_id == room.id,
                RoomMember.account_id == host_user.id,
                RoomMember.left_at.is_(None)
            )
        ).scalar_one_or_none()
        if host_member is None:
            raise exceptions.RequesterWrongException()

        if room.host_account_id != host_user.id:
            raise exceptions.RequesterWrongException()

        if host_user.id == target_account_id:
            raise exceptions.InvalidRequestException()

        room_member = session.execute(
            select(RoomMember).where(
                RoomMember.room_id == room.id,
                RoomMember.account_id == target_account_id,
                RoomMember.left_at.is_(None)
            )
        ).scalar_one_or_none()
        if room_member is None:
            raise exceptions.TargetMemberNotExistException()

        aborted_game: tuple[UUID, int] | None = None
        if room.state == "Playing":
            aborted_game = _abort_active_game(session, room)
            room.state = "Lobby"

        session.execute(
            update(RoomMember).where(
                RoomMember.id == room_member.id,
            ).values(
                left_at = func.now()
            )
        )

        if aborted_game is not None:
            _reset_non_host_ready(session, room)

        session.commit()
        return aborted_game
    except Exception:
        session.rollback()
        raise

T = TypeVar("T")

# Management operations lock Room then GameSession, while settlement locks
# GameSession then Room, so racing a final settlement can deadlock (40P01).
def run_room_management_with_retry(
    operation: Callable[[Session], T],
    session_factory: Callable[[], Session] | None = None,
)->T:
    create_session = session_factory or (lambda: Session(engine))
    last_error: OperationalError | None = None
    for _ in (0, 1):
        try:
            with create_session() as session:
                return operation(session)
        except OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) != "40P01":
                raise
            last_error = exc

    raise exceptions.RoomOperationConflictException() from last_error

def execute_kick_room_member(
    token: str,
    room_id: UUID,
    target_account_id: UUID,
)->tuple[UUID, int] | None:
    def operation(session: Session)->tuple[UUID, int] | None:
        user = auth.get_authenticated_account(
            session,
            token
        )
        return kick_room_member(
            session,
            user,
            room_id,
            target_account_id
        )

    return run_room_management_with_retry(operation)

def disband_room(
    session: Session,
    host_user: UserAccount,
    room_id: UUID,
)->tuple[UUID, int] | None:
    try:
        room = session.execute(
            select(Room).where(
                Room.id == room_id
            ).with_for_update()
        ).scalar_one_or_none()

        if room is None:
            raise exceptions.RoomNotExistException()

        if room.state not in ("Lobby", "Playing"):
            raise exceptions.RoomStateNotLobbyException()

        host_member = session.execute(
            select(RoomMember).where(
                RoomMember.room_id == room.id,
                RoomMember.account_id == host_user.id,
                RoomMember.left_at.is_(None)
            )
        ).scalar_one_or_none()
        if host_member is None:
            raise exceptions.RequesterWrongException()

        if room.host_account_id != host_user.id:
            raise exceptions.RequesterWrongException()

        aborted_game: tuple[UUID, int] | None = None
        if room.state == "Playing":
            aborted_game = _abort_active_game(session, room)

        _close_room(session, room)

        session.commit()
        return aborted_game
    except Exception:
        session.rollback()
        raise

def execute_disband_room(
    token: str,
    room_id: UUID,
)->tuple[UUID, int] | None:
    def operation(session: Session)->tuple[UUID, int] | None:
        user = auth.get_authenticated_account(
            session,
            token
        )
        return disband_room(
            session,
            user,
            room_id
        )

    return run_room_management_with_retry(operation)

@dataclass(frozen=True)
class RoomResumeResult:
    status: str  # "Unchanged" | "Resumed" | "Dissolved"
    game_session_id: UUID | None = None
    state_revision: int | None = None

@dataclass(frozen=True)
class AbandonedRoomDissolveResult:
    dissolved: bool
    game_session_id: UUID | None = None
    state_revision: int | None = None

def _shift_active_game_deadlines(
    session: Session,
    game_session: GameSession,
    delta,
)->None:
    active_turns = session.execute(
        select(GameTurn).where(
            GameTurn.game_session_id == game_session.id,
            GameTurn.ended_at.is_(None)
        ).with_for_update()
    ).scalars().all()
    for game_turn in active_turns:
        game_turn.deadline_at = game_turn.deadline_at + delta

    session.execute(
        update(GameTurnAbility).where(
            GameTurnAbility.game_session_id == game_session.id,
            GameTurnAbility.ended_at.is_(None)
        ).values(
            ability_deadline_at=(
                GameTurnAbility.ability_deadline_at + delta
            )
        )
    )

    active_rounds = session.execute(
        select(GameRound).where(
            GameRound.game_session_id == game_session.id,
            GameRound.state.in_(ACTIVE_GAME_ROUND_STATES)
        ).with_for_update()
    ).scalars().all()
    for game_round in active_rounds:
        if game_round.initial_peek_deadline_at is not None:
            game_round.initial_peek_deadline_at = (
                game_round.initial_peek_deadline_at + delta
            )
        if game_round.ready_deadline_at is not None:
            game_round.ready_deadline_at = (
                game_round.ready_deadline_at + delta
            )

def mark_room_all_offline(
    session: Session,
    room_id: UUID,
)->bool:
    try:
        room = session.execute(
            select(Room).where(
                Room.id == room_id
            ).with_for_update()
        ).scalar_one_or_none()

        if (room is None
            or room.state not in ("Lobby", "Playing")
            or room.all_offline_since is not None):
            session.commit()
            return False

        active_member_count = session.execute(
            select(func.count()).select_from(RoomMember).where(
                RoomMember.room_id == room.id,
                RoomMember.left_at.is_(None)
            )
        ).scalar_one()
        if active_member_count == 0:
            session.commit()
            return False

        room.all_offline_since = datetime.now(timezone.utc)
        session.commit()
        return True
    except Exception:
        session.rollback()
        raise

# Called when a member reconnects a paused Room. The pause duration is added
# back to every live deadline so the game resumes with the remaining time it
# had when the last member disconnected; a Room paused past the dissolve
# limit is dissolved instead of resumed.
def resume_room_after_offline(
    session: Session,
    room_id: UUID,
)->RoomResumeResult:
    try:
        room = session.execute(
            select(Room).where(
                Room.id == room_id
            ).with_for_update()
        ).scalar_one_or_none()

        if (room is None
            or room.state not in ("Lobby", "Playing")
            or room.all_offline_since is None):
            session.commit()
            return RoomResumeResult(status="Unchanged")

        now = datetime.now(timezone.utc)
        paused_for = now - room.all_offline_since

        if (paused_for.total_seconds()
            >= settings.room_offline_dissolve_seconds):
            aborted_game: tuple[UUID, int] | None = None
            if room.state == "Playing":
                aborted_game = _abort_active_game(session, room)
            _close_room(session, room)
            room.all_offline_since = None
            session.commit()
            if aborted_game is None:
                return RoomResumeResult(status="Dissolved")
            return RoomResumeResult(
                status="Dissolved",
                game_session_id=aborted_game[0],
                state_revision=aborted_game[1],
            )

        resumed_game: tuple[UUID, int] | None = None
        if room.state == "Playing":
            game_session = session.execute(
                select(GameSession).where(
                    GameSession.room_id == room.id,
                    GameSession.state == "Playing"
                ).with_for_update()
            ).scalar_one_or_none()
            if game_session is not None:
                _shift_active_game_deadlines(
                    session,
                    game_session,
                    paused_for
                )
                game_session.state_revision += 1
                resumed_game = (
                    game_session.id,
                    game_session.state_revision
                )

        room.all_offline_since = None
        session.commit()
        if resumed_game is None:
            return RoomResumeResult(status="Resumed")
        return RoomResumeResult(
            status="Resumed",
            game_session_id=resumed_game[0],
            state_revision=resumed_game[1],
        )
    except Exception:
        session.rollback()
        raise

# Re-checks the cutoff inside the locked transaction so a reconnect that
# resumed the Room first wins over the sweep.
def dissolve_abandoned_room(
    session: Session,
    room_id: UUID,
    cutoff: datetime,
)->AbandonedRoomDissolveResult:
    try:
        room = session.execute(
            select(Room).where(
                Room.id == room_id
            ).with_for_update()
        ).scalar_one_or_none()

        if (room is None
            or room.state not in ("Lobby", "Playing")
            or room.all_offline_since is None
            or room.all_offline_since > cutoff):
            session.commit()
            return AbandonedRoomDissolveResult(dissolved=False)

        aborted_game: tuple[UUID, int] | None = None
        if room.state == "Playing":
            aborted_game = _abort_active_game(session, room)

        _close_room(session, room)
        room.all_offline_since = None
        session.commit()

        if aborted_game is None:
            return AbandonedRoomDissolveResult(dissolved=True)
        return AbandonedRoomDissolveResult(
            dissolved=True,
            game_session_id=aborted_game[0],
            state_revision=aborted_game[1],
        )
    except Exception:
        session.rollback()
        raise

def execute_mark_room_all_offline(
    room_id: UUID,
)->bool:
    return run_room_management_with_retry(
        lambda session: mark_room_all_offline(session, room_id)
    )

def execute_resume_room_after_offline(
    room_id: UUID,
)->RoomResumeResult:
    return run_room_management_with_retry(
        lambda session: resume_room_after_offline(session, room_id)
    )

def execute_dissolve_abandoned_room(
    room_id: UUID,
    cutoff: datetime,
)->AbandonedRoomDissolveResult:
    return run_room_management_with_retry(
        lambda session: dissolve_abandoned_room(
            session,
            room_id,
            cutoff
        )
    )

def get_room_info(
    session: Session,
    user_account: UserAccount,
    room_id: UUID
)->RoomView:
    room = session.get(Room, room_id)
    if room is None:
        raise exceptions.RoomNotExistException()

    room_member = session.execute(
        select(RoomMember).where(
            RoomMember.room_id == room.id,
            RoomMember.account_id == user_account.id,
            RoomMember.left_at.is_(None)
        )
    ).scalar_one_or_none()
    if room_member is None:
        raise exceptions.RequesterWrongException()
    
    game_session_id = None
    if room.state == "Playing":
        game_session_id = session.execute(
            select(GameSession.id).where(
                GameSession.room_id == room_id,
                GameSession.state == "Playing"
            )
        ).scalar_one_or_none()
        if game_session_id is None:
            raise exceptions.InvalidGameStateException()

    members_info = session.execute(
        select(
            RoomMember.account_id,
            UserAccount.username,
            RoomMember.seat_index,
            RoomMember.is_ready
        ).join(
            UserAccount,
            RoomMember.account_id == UserAccount.id
        ).where(
            RoomMember.room_id == room_id,
            RoomMember.left_at.is_(None)
        ).order_by(
            RoomMember.seat_index
        )
    ).mappings().all()

    return RoomView(
        id=room.id,
        room_code=room.room_code,
        state=room.state,
        host_account_id=room.host_account_id,
        game_session_id=game_session_id,
        members=[
            RoomMemberView(
                account_id=member_info.account_id,
                username=member_info.username,
                seat_index=member_info.seat_index,
                is_ready=member_info.is_ready,
                is_host=(member_info.account_id == room.host_account_id)
            )
            for member_info in members_info
        ]
    )

def verify_room_subscription_permission(
    session: Session,
    account_id: UUID,
    room_id: UUID
)->bool:
    authorized_account_id = session.execute(
        select(RoomMember.account_id).join(
            Room,
            RoomMember.room_id == Room.id,
        ).where(
            Room.id == room_id,
            Room.state == "Lobby",
            RoomMember.account_id == account_id,
            RoomMember.left_at.is_(None),
        )
    ).scalar_one_or_none()
    return authorized_account_id is not None

def verify_room_ws_access(
    room_id: UUID,
    token: str
)->UUID|None:
    with Session(engine) as session:
        try:
            user = auth.get_authenticated_account(
                session,
                token
            )
        except (exceptions.InvalidCookieException,
                exceptions.HubUnavailableException):
            return None
        
        allowed = verify_room_subscription_permission(
            session,
            user.id,
            room_id
        )
        if not allowed:
            return None
        else:
            return user.id

def get_current_room(
    session: Session,
    user_account: UserAccount,
)->RoomView | None:
    room_id = session.execute(
        select(RoomMember.room_id).where(
            RoomMember.account_id == user_account.id,
            RoomMember.left_at.is_(None)
        )
    ).scalar_one_or_none()
    if room_id is None:
        return None

    return get_room_info(
        session,
        user_account,
        room_id
    )