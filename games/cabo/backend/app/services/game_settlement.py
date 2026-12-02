from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID
from collections import defaultdict

from sqlalchemy import select, func, update
from sqlalchemy.orm import Session

from app.game_logic import (build_cabo_deck, shuffle_deck,
                            deal_initial_cards,
                            INITIAL_PEEK_DURATION_SECONDS,
                            ROUND_INTERMISSION_DURATION_SECONDS)
from app.models import (GameCard, GamePlayer, GameRound, GameRoundResult,
                        GameSession, GameTurn, Room, RoomMember)


@dataclass(frozen=True)
class RoundSettlementResult:
    status: Literal["RoundIntermissionCreated", "GameCompleted"]
    next_round: GameRound | None
    winner_game_player_ids: list[UUID]


def _is_kamikaze_hand(hand_values: list[int]) -> bool:
    return sorted(hand_values) == [12, 12, 13, 13]


def _next_round_starting_player(
    players: list[GamePlayer],
    previous_starting_game_player_id: UUID | None,
    round_results: list[GameRoundResult],
)->GamePlayer:
    if not players:
        raise RuntimeError("A round requires at least two GamePlayers")

    lowest_score = min(result.round_score for result in round_results)
    candidate_ids = {
        result.game_player_id
        for result in round_results
        if result.round_score == lowest_score
    }
    candidates = [
        player
        for player in players
        if player.id in candidate_ids
    ]
    if not candidates:
        raise RuntimeError("Round results have no matching GamePlayer")

    players_by_id = {player.id: player for player in players}
    previous_starting_player = players_by_id.get(
        previous_starting_game_player_id
    )
    if previous_starting_player is None:
        raise RuntimeError("Round has no valid starting GamePlayer")

    ordered_players = sorted(players, key=lambda player: player.seat_index)
    start_index = next(
        index
        for index, player in enumerate(ordered_players)
        if player.id == previous_starting_player.id
    )
    rotated_players = (
        ordered_players[start_index:] +
        ordered_players[:start_index]
    )
    for player in rotated_players:
        if player.id in candidate_ids:
            return player

    raise RuntimeError("No next round starting GamePlayer found")


def _create_next_round_intermission(
    session: Session,
    game_session: GameSession,
    completed_round: GameRound,
    players: list[GamePlayer],
    round_results: list[GameRoundResult],
    settled_at: datetime,
)->GameRound:
    starting_player = _next_round_starting_player(
        players,
        completed_round.starting_game_player_id,
        round_results,
    )

    for player in players:
        player.next_round_ready = False

    next_round = GameRound(
        game_session_id=game_session.id,
        round_number=completed_round.round_number + 1,
        state="RoundIntermission",
        starting_game_player_id=starting_player.id,
        initial_peek_deadline_at=None,
        ready_deadline_at=(
            settled_at +
            timedelta(seconds=ROUND_INTERMISSION_DURATION_SECONDS)
        ),
        started_at=settled_at,
        ended_at=None,
    )
    session.add(next_round)
    session.flush()
    return next_round


def start_round_from_intermission(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    started_at: datetime,
)->GameRound:
    if (game_session.state != "Playing"
        or game_round.game_session_id != game_session.id
        or game_round.state != "RoundIntermission"
        or game_round.ready_deadline_at is None
    ):
        raise RuntimeError("Round is not awaiting to be started")

    players = session.execute(
        select(GamePlayer).where(
            GamePlayer.game_session_id == game_session.id,
        ).order_by(
            GamePlayer.seat_index
        )
    ).scalars().all()
    if not 2 <= len(players) <= 4:
        raise RuntimeError("A Round requires between two and four players")

    for player in players:
        player.initial_peek_completed = False
        player.initial_peek_1st_card_id = None
        player.initial_peek_2nd_card_id = None

    game_round.state = "InitialReveal"
    game_round.started_at = started_at
    game_round.initial_peek_deadline_at = (
        started_at + timedelta(seconds=INITIAL_PEEK_DURATION_SECONDS)
    )
    game_round.ready_deadline_at = None
    session.flush()

    shuffled_card_values = shuffle_deck(build_cabo_deck())
    deal_result = deal_initial_cards(
        shuffled_card_values,
        [player.seat_index for player in players],
    )

    players_by_seat = {player.seat_index: player for player in players}
    session.add_all([
        GameCard(
            game_session_id=game_session.id,
            game_round_id=game_round.id,
            value=card_value,
            location="Hand",
            owner_game_player_id=players_by_seat[seat_index].id,
            position=position,
            face_up=False,
        )
        for seat_index, card_values in deal_result.hands_by_seat.items()
        for position, card_value in enumerate(card_values)
    ])
    session.add(GameCard(
        game_session_id=game_session.id,
        game_round_id=game_round.id,
        value=deal_result.first_discard,
        location="DiscardPile",
        owner_game_player_id=None,
        position=0,
        face_up=True,
    ))
    session.add_all([
        GameCard(
            game_session_id=game_session.id,
            game_round_id=game_round.id,
            value=card_value,
            location="DrawPile",
            owner_game_player_id=None,
            position=position,
            face_up=False,
        )
        for position, card_value in enumerate(
            deal_result.remaining_draw_pile
        )
    ])
    session.flush()
    return game_round


def _return_room_to_lobby(
    session: Session,
    room_id: UUID,
)->None:
    room = session.get(Room, room_id, with_for_update=True)
    if room is None:
        raise RuntimeError("GameSession has no Room")

    if room.state != "Playing":
        raise RuntimeError("Room is not in Playing state")

    room.state = "Lobby"
    session.execute(
        update(RoomMember).where(
            RoomMember.room_id == room.id,
            RoomMember.left_at.is_(None),
            RoomMember.account_id != room.host_account_id,
        ).values(
            is_ready=False
        )
    )


def settle_round(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    settled_at: datetime,
)->RoundSettlementResult:
    if game_session.state != "Playing":
        raise RuntimeError("Only a Playing GameSession can settle a Round")

    if game_round.game_session_id != game_session.id:
        raise RuntimeError("Round does not belong to this GameSession")

    if game_round.state not in ("Playing", "FinalTurns", "Settling"):
        raise RuntimeError("Round is not in a settleable state")

    active_turn_count = session.execute(
        select(func.count()).select_from(GameTurn).where(
            GameTurn.game_session_id == game_session.id,
            GameTurn.game_round_id == game_round.id,
            GameTurn.ended_at.is_(None),
        )
    ).scalar_one()
    if active_turn_count != 0:
        raise RuntimeError("Cannot settle a Round with an active Turn")

    pending_action_card_count = session.execute(
        select(func.count()).select_from(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "PendingAction",
        )
    ).scalar_one()
    if pending_action_card_count != 0:
        raise RuntimeError("Cannot settle a Round with a PendingAction card")

    existing_result_count = session.execute(
        select(func.count()).select_from(GameRoundResult).where(
            GameRoundResult.game_round_id == game_round.id,
        )
    ).scalar_one()
    if existing_result_count != 0:
        raise RuntimeError("Round has already been settled")

    players = session.execute(
        select(GamePlayer).where(
            GamePlayer.game_session_id == game_session.id,
        ).order_by(
            GamePlayer.seat_index
        )
    ).scalars().all()
    if not 2 <= len(players) <= 4:
        raise RuntimeError("A Round requires between two and four players")

    hand_cards_by_player_id: dict[UUID, list[GameCard]] = defaultdict(list)
    hand_rows = session.execute(
        select(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "Hand",
        ).order_by(
            GameCard.owner_game_player_id,
            GameCard.position
        )
    ).scalars().all()
    for game_card in hand_rows:
        if game_card.owner_game_player_id is None:
            raise RuntimeError("A hand card has no owner")
        hand_cards_by_player_id[game_card.owner_game_player_id].append(
            game_card
        )

    hand_values_by_player_id: dict[UUID, list[int]] = {}
    hand_sum_by_player_id: dict[UUID, int] = {}
    for player in players:
        cards = hand_cards_by_player_id.get(player.id, [])
        if not cards:
            raise RuntimeError("A GamePlayer has no hand cards")
        values = [card.value for card in cards]
        hand_values_by_player_id[player.id] = values
        hand_sum_by_player_id[player.id] = sum(values)

    extra_penalty_by_player_id: dict[UUID, int] = defaultdict(int)
    penalty_rows = session.execute(
        select(
            GameTurn.game_player_id,
            func.coalesce(func.sum(GameTurn.extra_penalty_points), 0),
        ).where(
            GameTurn.game_session_id == game_session.id,
            GameTurn.game_round_id == game_round.id,
            GameTurn.extra_penalty_points > 0,
        ).group_by(
            GameTurn.game_player_id
        )
    ).all()
    for game_player_id, penalty_points in penalty_rows:
        extra_penalty_by_player_id[game_player_id] = int(penalty_points)

    kamikaze_player = next(
        (
            player
            for player in players
            if _is_kamikaze_hand(hand_values_by_player_id[player.id])
        ),
        None,
    )
    cabo_caller_id = game_round.cabo_caller_game_player_id
    if (cabo_caller_id is not None and
        cabo_caller_id not in hand_sum_by_player_id):
        raise RuntimeError("CABO caller is not a player in this Round")

    cabo_success: bool | None = None
    if kamikaze_player is None and cabo_caller_id is not None:
        lowest_hand_sum = min(hand_sum_by_player_id.values())
        cabo_success = (
            hand_sum_by_player_id[cabo_caller_id] <= lowest_hand_sum
        )

    round_results: list[GameRoundResult] = []
    for player in players:
        hand_sum = hand_sum_by_player_id[player.id]
        is_cabo_caller = player.id == cabo_caller_id
        is_kamikaze = (
            kamikaze_player is not None and
            player.id == kamikaze_player.id
        )
        if kamikaze_player is not None:
            round_score = 0 if is_kamikaze else 50
            extra_penalty_points = 0
            player_cabo_success = None
        else:
            extra_penalty_points = extra_penalty_by_player_id.get(
                player.id,
                0,
            )
            if is_cabo_caller:
                base_score = (
                    0
                    if cabo_success
                    else hand_sum + 10
                )
            else:
                base_score = hand_sum
            round_score = base_score + extra_penalty_points
            player_cabo_success = (
                cabo_success if is_cabo_caller else None
            )

        player.game_total += round_score
        reset_applied = False
        if (not player.score_reset_used and
            player.game_total == 100):
            player.game_total = 50
            player.score_reset_used = True
            reset_applied = True

        final_hand_values = [
            {
                "position": game_card.position,
                "value": game_card.value,
            }
            for game_card in hand_cards_by_player_id[player.id]
        ]
        round_result = GameRoundResult(
            game_session_id=game_session.id,
            game_round_id=game_round.id,
            game_player_id=player.id,
            hand_sum=hand_sum,
            round_score=round_score,
            extra_penalty_points=extra_penalty_points,
            is_cabo_caller=is_cabo_caller,
            cabo_success=player_cabo_success,
            is_kamikaze=is_kamikaze,
            game_total_after=player.game_total,
            reset_applied=reset_applied,
            final_hand_values=final_hand_values,
        )
        session.add(round_result)
        round_results.append(round_result)

    game_round.state = "Completed"
    game_round.ended_at = settled_at

    game_end = any(player.game_total > 100 for player in players)
    if game_end:
        lowest_total = min(player.game_total for player in players)
        total_candidates = {
            player.id
            for player in players
            if player.game_total == lowest_total
        }
        lowest_round_score = min(
            result.round_score
            for result in round_results
            if result.game_player_id in total_candidates
        )
        winner_ids = [
            result.game_player_id
            for result in round_results
            if (result.game_player_id in total_candidates and
                result.round_score == lowest_round_score)
        ]
        game_session.state = "Completed"
        game_session.ended_at = settled_at
        _return_room_to_lobby(session, game_session.room_id)
        session.flush()
        return RoundSettlementResult(
            status="GameCompleted",
            next_round=None,
            winner_game_player_ids=winner_ids,
        )

    next_round = _create_next_round_intermission(
        session,
        game_session,
        game_round,
        list(players),
        round_results,
        settled_at,
    )
    return RoundSettlementResult(
        status="RoundIntermissionCreated",
        next_round=next_round,
        winner_game_player_ids=[],
    )
