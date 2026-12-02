from uuid import UUID
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_, select
from datetime import datetime, timezone
from logging import getLogger
from time import monotonic
from threading import Event
import signal

from app.models import (GameRound, GameSession, GameTurn,
                        GameTurnAbility)
from app.database import engine
from app.services.game import (GAMEPLAY_ROUND_STATES, expire_game_turn,
                               expire_initial_peek,
                               expire_round_intermission)
from app.logging_config import configure_logging
from app.config import settings

logger = getLogger(__name__)
stop_event = Event()
retry_after_by_game_ids: dict[UUID, float] = {}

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
        ).where(
            GameSession.state == "Playing",
            GameSession.ended_at.is_(None),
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
        ).where(
            GameSession.state == "Playing",
            GameSession.ended_at.is_(None),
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

def process_due_timeouts()->list[tuple[UUID, int]]:
    clear_retry_after_games()
    return (
        process_initial_peek_timeout() +
        process_round_intermission_timeout() +
        process_game_turn_timeout()
    )

def clear_retry_after_games()->None:
    now = monotonic()
    for game_id, deadline in retry_after_by_game_ids.copy().items():
        if now >= deadline:
            retry_after_by_game_ids.pop(game_id)

def run_game_timeout_worker()->None:
    configure_logging()

    signal.signal(signal.SIGTERM, signal_handle)
    signal.signal(signal.SIGINT, signal_handle)

    while not stop_event.is_set():
        process_due_timeouts()
        stop_event.wait(settings.game_timeout_poll_interval_seconds)

if __name__ == "__main__":
    run_game_timeout_worker()