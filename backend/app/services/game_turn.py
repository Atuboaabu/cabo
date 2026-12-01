from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.game_logic.config import TURN_DURATION_SECONDS
from app.models import GameCard, GamePlayer, GameRound, GameSession, GameTurn
from app.services import game_settlement


@dataclass(frozen=True)
class TurnAdvanceResult:
    status: Literal[
        "NextTurnCreated",
        "FinalTurnCreated",
        "RoundIntermissionCreated",
        "GameCompleted",
    ]
    next_turn: GameTurn | None
    next_round: GameRound | None = None


def count_draw_pile_cards(
    session: Session,
    game_session_id: UUID,
    game_round_id: UUID,
) -> int:
    return session.execute(
        select(func.count()).select_from(GameCard).where(
            GameCard.game_session_id == game_session_id,
            GameCard.game_round_id == game_round_id,
            GameCard.location == "DrawPile",
        )
    ).scalar_one()


def _get_round_players(
    session: Session,
    game_session_id: UUID,
)->list[GamePlayer]:
    return session.execute(
        select(GamePlayer).where(
            GamePlayer.game_session_id == game_session_id,
        ).order_by(
            GamePlayer.seat_index
        )
    ).scalars().all()


def select_next_game_player(
    session: Session,
    game_session_id: UUID,
    current_seat_index: int,
) -> GamePlayer:
    players = _get_round_players(session, game_session_id)
    if len(players) < 2:
        raise RuntimeError("A round requires at least two GamePlayers")

    return next(
        (
            player
            for player in players
            if player.seat_index > current_seat_index
        ),
        players[0],
    )


def _select_next_final_turn_player(
    session: Session,
    game_session_id: UUID,
    game_round_id: UUID,
    current_seat_index: int,
    cabo_caller_game_player_id: UUID,
)->GamePlayer:
    players = _get_round_players(session, game_session_id)
    completed_final_turn_player_ids = set(session.execute(
        select(GameTurn.game_player_id).where(
            GameTurn.game_session_id == game_session_id,
            GameTurn.game_round_id == game_round_id,
            GameTurn.is_final_turn.is_(True),
            GameTurn.state == "Completed",
        )
    ).scalars().all())

    current_index = next(
        (
            index
            for index, player in enumerate(players)
            if player.seat_index == current_seat_index
        ),
        None,
    )
    if current_index is None:
        raise RuntimeError("Current Turn has no GamePlayer in this GameSession")

    ordered_players = players[current_index + 1:] + players[:current_index + 1]
    for player in ordered_players:
        if player.id == cabo_caller_game_player_id:
            continue
        if player.id in completed_final_turn_player_ids:
            continue
        return player

    raise RuntimeError("No remaining Final Turn player found")


def _create_game_turn(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_player: GamePlayer,
    previous_turn_number: int,
    is_final_turn: bool,
    now: datetime,
)->GameTurn:
    game_turn = GameTurn(
        game_session_id=game_session.id,
        game_round_id=game_round.id,
        game_player_id=game_player.id,
        turn_number=previous_turn_number + 1,
        state="AwaitingAction",
        started_at=now,
        deadline_at=now + timedelta(seconds=TURN_DURATION_SECONDS),
        is_final_turn=is_final_turn,
    )
    session.add(game_turn)
    session.flush()
    return game_turn


def _settle_round(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    now: datetime,
)->TurnAdvanceResult:
    game_round.state = "Settling"
    session.flush()

    settlement = game_settlement.settle_round(
        session,
        game_session,
        game_round,
        now,
    )
    if settlement.status == "GameCompleted":
        return TurnAdvanceResult(
            status="GameCompleted",
            next_turn=None,
            next_round=None,
        )

    return TurnAdvanceResult(
        status="RoundIntermissionCreated",
        next_turn=None,
        next_round=settlement.next_round,
    )


def advance_turn_after_completion(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    completed_turn: GameTurn,
)->TurnAdvanceResult:
    """Schedule the successor Turn or settle the Round exactly once.

    The caller owns the transaction and the single state_revision bump.
    """
    if completed_turn.game_session_id != game_session.id:
        raise RuntimeError("Completed Turn does not belong to this GameSession")

    if game_round.game_session_id != game_session.id:
        raise RuntimeError("Active Round does not belong to this GameSession")

    if game_session.state != "Playing":
        raise RuntimeError("GameSession is not in Playing state")

    if game_round.state not in ("Playing", "FinalTurns"):
        raise RuntimeError("GameRound is not in an active gameplay state")

    if completed_turn.game_round_id != game_round.id:
        raise RuntimeError("Completed Turn does not belong to the active Round")

    if completed_turn.state != "Completed" or completed_turn.ended_at is None:
        raise RuntimeError("Turn must be completed before scheduling a successor")

    active_turn_count = session.execute(
        select(func.count()).select_from(GameTurn).where(
            GameTurn.game_session_id == game_session.id,
            GameTurn.game_round_id == game_round.id,
            GameTurn.ended_at.is_(None),
        )
    ).scalar_one()
    if active_turn_count != 0:
        raise RuntimeError("GameRound already has an active Turn")

    latest_turn_number = session.execute(
        select(func.max(GameTurn.turn_number)).where(
            GameTurn.game_session_id == game_session.id,
        )
    ).scalar_one()
    if latest_turn_number != completed_turn.turn_number:
        raise RuntimeError("Only the latest completed Turn can schedule a successor")

    current_player = session.get(GamePlayer, completed_turn.game_player_id)
    if current_player is None or current_player.game_session_id != game_session.id:
        raise RuntimeError("Completed Turn has no GamePlayer in this GameSession")

    pending_action_card_count = session.execute(
        select(func.count()).select_from(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "PendingAction",
        )
    ).scalar_one()
    if pending_action_card_count != 0:
        raise RuntimeError("Completed Turn still has a PendingAction card")

    now = datetime.now(timezone.utc)

    if (game_round.state == "Playing" and
        game_round.cabo_caller_game_player_id is not None):
        game_round.state = "FinalTurns"
        session.flush()

    draw_pile_card_count = count_draw_pile_cards(
        session,
        game_session.id,
        game_round.id,
    )

    if game_round.state == "FinalTurns":
        players = _get_round_players(session, game_session.id)
        completed_final_turn_count = session.execute(
            select(func.count()).select_from(GameTurn).where(
                GameTurn.game_session_id == game_session.id,
                GameTurn.game_round_id == game_round.id,
                GameTurn.is_final_turn.is_(True),
                GameTurn.state == "Completed",
            )
        ).scalar_one()
        all_final_turns_completed = (
            completed_final_turn_count >= len(players) - 1
        )

        if draw_pile_card_count == 0 or all_final_turns_completed:
            return _settle_round(session, game_session, game_round, now)

        if game_round.cabo_caller_game_player_id is None:
            raise RuntimeError("FinalTurns Round has no CABO caller")

        next_player = _select_next_final_turn_player(
            session,
            game_session.id,
            game_round.id,
            current_player.seat_index,
            game_round.cabo_caller_game_player_id,
        )
        next_turn = _create_game_turn(
            session,
            game_session,
            game_round,
            next_player,
            completed_turn.turn_number,
            is_final_turn=True,
            now=now,
        )
        return TurnAdvanceResult(
            status="FinalTurnCreated",
            next_turn=next_turn,
            next_round=None,
        )

    if draw_pile_card_count == 0:
        return _settle_round(session, game_session, game_round, now)

    next_player = select_next_game_player(
        session,
        game_session.id,
        current_player.seat_index,
    )
    next_turn = _create_game_turn(
        session,
        game_session,
        game_round,
        next_player,
        completed_turn.turn_number,
        is_final_turn=False,
        now=now,
    )
    return TurnAdvanceResult(
        status="NextTurnCreated",
        next_turn=next_turn,
        next_round=None,
    )
