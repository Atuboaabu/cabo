from uuid import UUID
from dataclasses import dataclass
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_, select
from datetime import datetime, timedelta, timezone
from logging import getLogger
from time import monotonic
from threading import Event
import signal

from app.models import (GameRound, GameSession, GameTurn,
                        GameTurnAbility, Room)
from app.database import engine
from app.services import room as room_service
from app.services.game import (GAMEPLAY_ROUND_STATES, expire_game_turn,
                               expire_initial_peek,
                               expire_round_intermission)
from app.logging_config import configure_logging
from app.config import settings

logger = getLogger(__name__)
stop_event = Event()
retry_after_by_game_ids: dict[UUID, float] = {}
retry_after_by_room_ids: dict[UUID, float] = {}

@dataclass(frozen=True)
class WorkerTickResult:
    transitioned_games: list[tuple[UUID, int]]
    dissolved_rooms: list[tuple[UUID, UUID | None, int | None]]

def signal_handle(signum, frame):
    stop_event.set()

def find_expired_initial_game_ids(
    session: Session,
    limit: int,
    exclude_game_ids: list[UUID]
)->list[UUID]:
    assert limit > 0

    now = datetime.now(timezone.utc)
    game_ids = session.execute(
        select(GameSession.id).join(
            GameRound,
            GameRound.game_session_id == GameSession.id
        ).join(
            Room,
            Room.id == GameSession.room_id
        ).where(
            GameSession.state == "Playing",
            GameSession.ended_at.is_(None),
            Room.all_offline_since.is_(None),
            GameRound.state == "InitialReveal",
            GameRound.initial_peek_deadline_at.is_not(None),
            GameRound.initial_peek_deadline_at <= now,
            GameSession.id.not_in(exclude_game_ids)
        ).order_by(
            GameRound.initial_peek_deadline_at,
            GameSession.id
        ).limit(
            limit=limit
        )
    ).scalars().all()

    return list(game_ids)

def find_expired_round_intermission_ids(
    session: Session,
    limit: int,
    exclude_game_ids: list[UUID]
)->list[UUID]:
    assert limit > 0

    now = datetime.now(timezone.utc)
    game_ids = session.execute(
        select(GameSession.id).join(
            GameRound,
            GameRound.game_session_id == GameSession.id
        ).join(
            Room,
            Room.id == GameSession.room_id
        ).where(
            GameSession.state == "Playing",
            GameSession.ended_at.is_(None),
            Room.all_offline_since.is_(None),
            GameRound.state == "RoundIntermission",
            GameRound.ready_deadline_at.is_not(None),
            GameRound.ready_deadline_at <= now,
            GameSession.id.not_in(exclude_game_ids)
        ).order_by(
            GameRound.ready_deadline_at,
            GameSession.id
        ).limit(
            limit=limit
        )
    ).scalars().all()

    return list(game_ids)

def find_expired_game_turn_ids(
    session: Session,
    limit: int,
    exclude_game_ids: list[UUID]
)->list[UUID]:
    assert limit > 0

    now = datetime.now(timezone.utc)
    game_ids = session.execute(
        select(GameSession.id).join(
            GameRound,
            GameRound.game_session_id == GameSession.id
        ).join(
            Room,
            Room.id == GameSession.room_id
        ).join(
            GameTurn,
            and_(
                GameTurn.game_session_id == GameSession.id,
                GameTurn.game_round_id == GameRound.id,
                GameTurn.ended_at.is_(None)
            )
        ).outerjoin(
            GameTurnAbility,
            and_(
                GameTurnAbility.game_turn_id == GameTurn.id,
                GameTurnAbility.ended_at.is_(None)
            )
        ).where(
            GameSession.state == "Playing",
            GameSession.ended_at.is_(None),
            Room.all_offline_since.is_(None),
            GameRound.state.in_(GAMEPLAY_ROUND_STATES),
            or_(
                GameTurn.deadline_at <= now,
                and_(
                    GameTurn.state.in_(
                        ("AwaitingAbilityTarget",
                         "AwaitingRevealConfirmation")
                    ),
                    GameTurnAbility.id.is_not(None),
                    GameTurnAbility.ability_deadline_at <= now
                )
            ),
            GameSession.id.not_in(exclude_game_ids)
        ).order_by(
            GameTurn.deadline_at,
            GameSession.id
        ).limit(
            limit=limit
        )
    ).scalars().all()

    return list(game_ids)

def find_abandoned_room_ids(
    session: Session,
    limit: int,
    exclude_room_ids: list[UUID],
    cutoff: datetime | None = None,
)->list[UUID]:
    assert limit > 0

    if cutoff is None:
        cutoff = datetime.now(timezone.utc) - timedelta(
            seconds=settings.room_offline_dissolve_seconds
        )

    room_ids = session.execute(
        select(Room.id).where(
            Room.state.in_(("Lobby", "Playing")),
            Room.all_offline_since.is_not(None),
            Room.all_offline_since <= cutoff,
            Room.id.not_in(exclude_room_ids)
        ).order_by(
            Room.all_offline_since,
            Room.id
        ).limit(
            limit=limit
        )
    ).scalars().all()

    return list(room_ids)

def process_abandoned_rooms()->list[tuple[UUID, UUID | None, int | None]]:
    cutoff = datetime.now(timezone.utc) - timedelta(
        seconds=settings.room_offline_dissolve_seconds
    )
    try:
        with Session(engine) as session:
            abandoned_room_ids = find_abandoned_room_ids(
                session,
                settings.game_timeout_batch_size,
                list(retry_after_by_room_ids.keys()),
                cutoff
            )

        if not abandoned_room_ids:
            return []
    except Exception as exc:
        logger.exception(
            "find abandoned rooms occurs exception",
            exc_info=exc
        )
        return []

    dissolved_rooms: list[tuple[UUID, UUID | None, int | None]] = []
    for room_id in abandoned_room_ids:
        if stop_event.is_set():
            break

        try:
            with Session(engine) as session:
                result = room_service.dissolve_abandoned_room(
                    session,
                    room_id,
                    cutoff
                )

                if not result.dissolved:
                    continue

                retry_after_by_room_ids.pop(room_id, None)
                dissolved_rooms.append(
                    (
                        room_id,
                        result.game_session_id,
                        result.state_revision
                    )
                )
                logger.info(
                    "room %s dissolved after all members offline",
                    room_id
                )
        except Exception as exc:
            retry_after_by_room_ids[room_id] = monotonic() + 5.0
            logger.exception(
                "room %s dissolve occurs exception",
                room_id,
                exc_info=exc
            )
            continue

    return dissolved_rooms

def process_initial_peek_timeout()->list[tuple[UUID, int]]:
    try:
        with Session(engine) as session:
            timeout_game_session_ids = find_expired_initial_game_ids(
                session,
                settings.game_timeout_batch_size,
                list(retry_after_by_game_ids.keys())
            )
        
        if not timeout_game_session_ids:
            return []
    except Exception as exc:
        logger.exception(
            "find expired game occurs exception",
            exc_info=exc
        )
        return []

    transitioned_game_ids: list[tuple[UUID, int]] = []
    for game_session_id in timeout_game_session_ids:
        if stop_event.is_set():
            break

        try:
            with Session(engine) as session:
                result = expire_initial_peek(
                    session,
                    game_session_id
                )

                if result.status == "NotDue":
                    continue
                elif result.status == "NotApplicable":
                    continue
                elif result.status == "Transitioned":
                    retry_after_by_game_ids.pop(game_session_id, None)
                    state_revision = session.execute(
                        select(GameSession.state_revision).where(
                            GameSession.id == game_session_id
                        )
                    ).scalar_one()
                    transitioned_game_ids.append(
                        (game_session_id, state_revision)
                    )
                    logger.info(
                        "game %s expire initial peek transition success", game_session_id
                    )
        except Exception as exc:
            retry_after_by_game_ids[game_session_id] = (
                monotonic() + 5.0
            )
            logger.exception(
                "game %s expire initial peek occurs exception",
                game_session_id,
                exc_info=exc
            )
            continue

    return transitioned_game_ids

def process_round_intermission_timeout()->list[tuple[UUID, int]]:
    try:
        with Session(engine) as session:
            timeout_game_session_ids = find_expired_round_intermission_ids(
                session,
                settings.game_timeout_batch_size,
                list(retry_after_by_game_ids.keys())
            )

        if not timeout_game_session_ids:
            return []
    except Exception as exc:
        logger.exception(
            "find expired round intermission occurs exception",
            exc_info=exc
        )
        return []

    transitioned_game_ids: list[tuple[UUID, int]] = []
    for game_session_id in timeout_game_session_ids:
        if stop_event.is_set():
            break

        try:
            with Session(engine) as session:
                result = expire_round_intermission(
                    session,
                    game_session_id
                )

                if result.status == "Transitioned":
                    retry_after_by_game_ids.pop(game_session_id, None)
                    state_revision = session.execute(
                        select(GameSession.state_revision).where(
                            GameSession.id == game_session_id
                        )
                    ).scalar_one()
                    transitioned_game_ids.append(
                        (game_session_id, state_revision)
                    )
                    logger.info(
                        "game %s expire round intermission transition success",
                        game_session_id
                    )
        except Exception as exc:
            retry_after_by_game_ids[game_session_id] = (
                monotonic() + 5.0
            )
            logger.exception(
                "game %s expire round intermission occurs exception",
                game_session_id,
                exc_info=exc
            )
            continue

    return transitioned_game_ids

def process_game_turn_timeout()->list[tuple[UUID, int]]:
    try:
        with Session(engine) as session:
            timeout_game_session_ids = find_expired_game_turn_ids(
                session,
                settings.game_timeout_batch_size,
                list(retry_after_by_game_ids.keys())
            )

        if not timeout_game_session_ids:
            return []
    except Exception as exc:
        logger.exception(
            "find expired game turn occurs exception",
            exc_info=exc
        )
        return []

    transitioned_game_ids: list[tuple[UUID, int]] = []
    for game_session_id in timeout_game_session_ids:
        if stop_event.is_set():
            break

        try:
            with Session(engine) as session:
                result = expire_game_turn(
                    session,
                    game_session_id
                )

                if result.status == "Transitioned":
                    retry_after_by_game_ids.pop(game_session_id, None)
                    state_revision = session.execute(
                        select(GameSession.state_revision).where(
                            GameSession.id == game_session_id
                        )
                    ).scalar_one()
                    transitioned_game_ids.append(
                        (game_session_id, state_revision)
                    )
                    logger.info(
                        "game %s expire turn transition success", game_session_id
                    )
        except Exception as exc:
            retry_after_by_game_ids[game_session_id] = (
                monotonic() + 5.0
            )
            logger.exception(
                "game %s expire turn occurs exception",
                game_session_id,
                exc_info=exc
            )
            continue

    return transitioned_game_ids

def process_due_timeouts()->WorkerTickResult:
    clear_retry_after_games()
    clear_retry_after_rooms()
    transitioned_games = (
        process_initial_peek_timeout() +
        process_round_intermission_timeout() +
        process_game_turn_timeout()
    )
    dissolved_rooms = process_abandoned_rooms()
    return WorkerTickResult(
        transitioned_games=transitioned_games,
        dissolved_rooms=dissolved_rooms,
    )

def clear_retry_after_games()->None:
    now = monotonic()
    for game_id, deadline in retry_after_by_game_ids.copy().items():
        if now >= deadline:
            retry_after_by_game_ids.pop(game_id)

def clear_retry_after_rooms()->None:
    now = monotonic()
    for room_id, deadline in retry_after_by_room_ids.copy().items():
        if now >= deadline:
            retry_after_by_room_ids.pop(room_id)

def run_game_timeout_worker()->None:
    configure_logging()

    signal.signal(signal.SIGTERM, signal_handle)
    signal.signal(signal.SIGINT, signal_handle)

    while not stop_event.is_set():
        process_due_timeouts()
        stop_event.wait(settings.game_timeout_poll_interval_seconds)

if __name__ == "__main__":
    run_game_timeout_worker()