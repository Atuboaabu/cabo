from uuid import UUID, uuid4
from sqlalchemy.orm import Session
from sqlalchemy import select, exists, update, func
from datetime import datetime, timezone, timedelta
import random
from collections import defaultdict

from app.models import (UserAccount, Room, RoomMember,
                        GameSession, GamePlayer, GameRound, GameCard,
                        GameTurn, GameTurnReplace, GameTurnAbility,
                        GameRoundResult)
from app.exc import exceptions
from app.schemas import (GameStartResponse, InitialPeekResult,
                         InitialPeekCompleteResult, InitialPeekTimeoutResult,
                         ReadyForNextRoundResult,
                         RoundIntermissionTimeoutResult,
                         GamePlayerView, GameView, FaceDownCardView, FaceUpCardView,
                         CardView, DrawPileView, DiscardPileView, DrawPilePrivateView, 
                         ActiveTurnView, InitialPeekCardView,
                         InitialPeekPrivateView, TakeFromDiscardPileResult,
                         DecisionContextView, DecisionTargetView,
                         DrawPileMainCardDecisionView,
                         DiscardPileMainCardDecisionView,
                         ReplacePlacementView, GameTurnTimeoutResult,
                         PublicAbilityView, AbilityTargetContextView,
                         AbilityRevealContextView, AbilityRevealView,
                         RoundResultCardView, PlayerRoundResultView,
                         RoundResultView, RoundResultPlayerSummaryView,
                         RoundResultSummaryView, GamePlayerProgressView,
                         GameResultView)
from app.database import engine
from app.services import auth, game_context, game_settlement
from app.services.game_turn import advance_turn_after_completion
from app.game_logic import (build_cabo_deck, shuffle_deck, deal_initial_cards,
                            INITIAL_PEEK_DURATION_SECONDS, TURN_DURATION_SECONDS,
                            PEEK_SPY_DURATION_SECONDS)

ROUND_STATE_TO_LEGACY_PHASE = {
    "RoundIntermission": "RoundIntermission",
    "InitialReveal": "InitialPeek",
    "Playing": "PlayerTurn",
    "FinalTurns": "FinalTurns",
    "Settling": "Settling",
}

GAMEPLAY_ROUND_STATES = ("Playing", "FinalTurns")

def _ensure_gameplay_round(game_round: GameRound)->None:
    if game_round.state == "RoundIntermission":
        raise exceptions.RoundIntermissionException()
    if game_round.state not in GAMEPLAY_ROUND_STATES:
        raise exceptions.InvalidGameStateException()

ABILITY_BY_CARD_VALUE = {
    7: "Peek",
    8: "Peek",
    9: "Spy",
    10: "Spy",
    11: "Swap",
    12: "Swap",
}

def validate_start_game(
    session: Session,
    host_user: UserAccount,
    room_id: UUID
)->tuple[Room, list[RoomMember]]:
    room = session.execute(
        select(Room).where(Room.id == room_id).with_for_update()
    ).scalar_one_or_none()

    if room is None:
        raise exceptions.RoomNotExistException()
    
    if room.state != "Lobby":
        raise exceptions.RoomStateNotLobbyException()
    
    room_members = session.execute(
        select(RoomMember).where(
            RoomMember.room_id == room_id,
            RoomMember.left_at.is_(None)
        )
    ).scalars().all()

    if host_user.id != room.host_account_id:
        raise exceptions.RequesterWrongException()
    
    if not any(
        member.account_id == host_user.id
        for member in room_members
    ):
        raise exceptions.RequesterWrongException()

    if not 2 <= len(room_members) <= 4:
        raise exceptions.GamePlayerCountInvalidException()
    
    all_members_ready = all(
        member.is_ready
        for member in room_members
        if member.account_id != host_user.id
    )
    if not all_members_ready:
        raise exceptions.GameMembersNotReadyException()
    
    return (room, list(room_members))

def start_game(
    session: Session,
    host_user: UserAccount,
    room_id: UUID
)->GameSession:
    try:
        room, members = validate_start_game(
            session,
            host_user,
            room_id
        )
        room.state = "Playing"

        now = datetime.now(timezone.utc)
        game_session = GameSession(
            room_id=room.id,
            state="Playing",
            started_at=now,
            ended_at=None,
        )
        session.add(game_session)
        session.flush()

        assert game_session.id is not None

        game_round = GameRound(
            game_session_id=game_session.id,
            round_number=1,
            state="InitialReveal",
            starting_game_player_id=None,
            initial_peek_deadline_at=None,
            started_at=now,
            ended_at=None,
        )
        session.add(game_round)
        session.flush()

        game_players_by_seat: dict[int, GamePlayer] = {}
        for member in members:
            game_player = GamePlayer(
                game_session_id=game_session.id,
                account_id=member.account_id,
                seat_index=member.seat_index,
            )
            session.add(game_player)
            game_players_by_seat[member.seat_index] = game_player
        session.flush()
        
        shuffled_card_values = shuffle_deck(build_cabo_deck())
        initial_deal_result = deal_initial_cards(
            shuffled_card_values,
            list(game_players_by_seat.keys())
        )

        hand_cards = (
            GameCard(
                game_session_id=game_session.id,
                game_round_id=game_round.id,
                value=card_value,
                location="Hand",
                owner_game_player_id=game_players_by_seat[seat_index].id,
                position=position
            )
            for seat_index, card_values in initial_deal_result.hands_by_seat.items()
            for position, card_value in enumerate(card_values)
        )
        session.add_all(hand_cards)

        first_discard_card = GameCard(
            game_session_id=game_session.id,
            game_round_id=game_round.id,
            value=initial_deal_result.first_discard,
            location="DiscardPile",
            owner_game_player_id=None,
            position=0,
            face_up = True
        )
        session.add(first_discard_card)

        draw_cards = (
            GameCard(
                game_session_id=game_session.id,
                game_round_id=game_round.id,
                value=card_value,
                location="DrawPile",
                owner_game_player_id=None,
                position=index
            )
            for index, card_value in enumerate(initial_deal_result.remaining_draw_pile)
        )
        session.add_all(draw_cards)
        session.flush()

        game_round.initial_peek_deadline_at = (
            datetime.now(timezone.utc) +
            timedelta(seconds=INITIAL_PEEK_DURATION_SECONDS)
        )

        session.commit()
        return game_session
    except Exception:
        session.rollback()
        raise

def execute_start_game(
    token: str,
    room_id: UUID
)->GameStartResponse:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        game_session = start_game(
            session,
            user,
            room_id
        )

        return GameStartResponse(
            id=game_session.id,
            room_id=game_session.room_id,
            state=game_session.state,
            started_at=game_session.started_at
        )

def apply_initial_peek(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    position: int
)->InitialPeekResult:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )
    
    if not (game_session.state == "Playing" 
            and game_round.state == "InitialReveal"
        ):
        raise exceptions.InvalidGameStateException()
    
    if game_player.initial_peek_completed:
        raise exceptions.InitialPeekCompletedException()
    
    game_card = session.execute(
        select(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.owner_game_player_id == game_player.id,
            GameCard.location == "Hand",
            GameCard.position == position,
        )
    ).scalar_one_or_none()
    if game_card is None:
        raise exceptions.InvalidPeekTargetException(position)
    
    if (game_player.initial_peek_1st_card_id == game_card.id 
        or game_player.initial_peek_2nd_card_id == game_card.id
    ):
        raise exceptions.RepeatedPeekException(position)

    if not (game_round.initial_peek_deadline_at is not None
        and game_round.initial_peek_deadline_at > datetime.now(timezone.utc)
    ):
        raise exceptions.InitialPeekExpiredException()

    if game_player.initial_peek_1st_card_id is None:
        game_player.initial_peek_1st_card_id = game_card.id
        remaining_peek_count=1
    elif game_player.initial_peek_2nd_card_id is None:
        game_player.initial_peek_2nd_card_id = game_card.id
        remaining_peek_count=0
    else:
        raise exceptions.InitialPeekCountExceedException()
    
    game_session.state_revision += 1

    result = InitialPeekResult(
        position=position,
        value=game_card.value,
        remaining_peek_count=remaining_peek_count,
        deadline_at=game_round.initial_peek_deadline_at,
    )
    return result

def initial_peek(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    position: int
)-> InitialPeekResult:
    try:
        result = apply_initial_peek(
            session,
            user_account,
            game_session_id,
            position
        )

        session.commit()

        return result
    except Exception:
        session.rollback()
        raise

def _create_first_game_turn(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
)->GameTurn:
    if not (game_session.state == "Playing" 
        and game_round.game_session_id == game_session.id
        and game_round.state == "InitialReveal"
    ):
        raise exceptions.InvalidGameStateException()

    players = session.execute(
        select(GamePlayer).where(
            GamePlayer.game_session_id == game_session.id
        )
    ).scalars().all()

    if not 2 <= len(players) <= 4:
        raise exceptions.GamePlayerCountInvalidException()

    if not all(
        player.initial_peek_completed
        for player in players
    ):
        raise exceptions.InitialPeekNotCompletedException()
    
    turn_created = session.execute(
        select(
            exists().where(
                GameTurn.game_round_id == game_round.id,
            )
        )
    ).scalar_one()
    if turn_created:
        raise exceptions.GameTurnAlreadyCreatedException()
    
    if game_round.starting_game_player_id is None:
        first_player = random.choice(players)
        game_round.starting_game_player_id = first_player.id
    else:
        first_player = next(
            (player for player in players
             if player.id == game_round.starting_game_player_id),
            None
        )
        if first_player is None:
            raise exceptions.InvalidGameStateException()

    last_turn_number = session.execute(
        select(func.max(GameTurn.turn_number)).where(
            GameTurn.game_session_id == game_session.id
        )
    ).scalar_one_or_none()

    now=datetime.now(timezone.utc)
    first_game_turn = GameTurn(
        game_session_id=game_session.id,
        game_round_id=game_round.id,
        game_player_id=first_player.id,
        turn_number=(last_turn_number or 0) + 1,
        state="AwaitingAction",
        started_at=now,
        deadline_at=now+timedelta(seconds=TURN_DURATION_SECONDS),
        ended_at=None
    )
    session.add(first_game_turn)
    session.flush()
    return first_game_turn

def _transition_to_player_turn(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
)->GameTurn:
    first_game_turn = _create_first_game_turn(
        session,
        game_session,
        game_round
    )

    game_round.state = "Playing"
    session.flush()

    return first_game_turn

def apply_complete_initial_peek(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID
)->InitialPeekCompleteResult:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if not (game_session.state == "Playing" 
        and game_round.state == "InitialReveal"
    ):
        raise exceptions.InvalidGameStateException()

    if game_player.initial_peek_completed:
        raise exceptions.InitialPeekCompletedException()

    if not (game_round.initial_peek_deadline_at is not None
        and game_round.initial_peek_deadline_at > datetime.now(timezone.utc)
    ):
        raise exceptions.InitialPeekExpiredException()

    game_player.initial_peek_completed = True
    session.flush()

    has_uncompleted_players = session.execute(
        select(
            exists().where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.initial_peek_completed == False
            )
        )
    ).scalar_one()

    result = InitialPeekCompleteResult(
        all_players_completed = not has_uncompleted_players
    )

    if not has_uncompleted_players:
        _transition_to_player_turn(
            session,
            game_session,
            game_round
        )

    game_session.state_revision += 1
    
    session.flush()
    return result


def complete_initial_peek(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID
)->InitialPeekCompleteResult:
    try:
        result = apply_complete_initial_peek(
            session,
            user_account,
            game_session_id
        )
        session.commit()

        return result
    except Exception:
        session.rollback()
        raise

def apply_ready_for_next_round(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID
)->ReadyForNextRoundResult:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if not (game_session.state == "Playing" 
        and game_round.state == "RoundIntermission"
    ):
        raise exceptions.InvalidGameStateException()

    if (game_round.ready_deadline_at is None
        or game_player.next_round_ready
    ):
        raise exceptions.InvalidGameStateException()

    game_player.next_round_ready = True
    session.flush()

    has_unready_player = session.execute(
        select(
            exists().where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.next_round_ready == False
            )
        )
    ).scalar_one()

    if not has_unready_player:
        game_settlement.start_round_from_intermission(
            session,
            game_session,
            game_round,
            datetime.now(timezone.utc)
        )

    game_session.state_revision += 1
    session.flush()
    return ReadyForNextRoundResult(
        all_players_ready=not has_unready_player
    )

def get_game_result(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->GameResultView:
    try:
        game_session = session.get(GameSession, game_session_id)
        if game_session is None:
            raise exceptions.GameNotAccessibleException()

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()
        if game_player is None:
            raise exceptions.GameNotAccessibleException()

        players_info = session.execute(
            select(
                GamePlayer,
                UserAccount.username,
            ).join(
                UserAccount,
                GamePlayer.account_id == UserAccount.id
            ).where(
                GamePlayer.game_session_id == game_session_id
            ).order_by(
                GamePlayer.seat_index
            )
        ).all()
        if not 2 <= len(players_info) <= 4:
            raise exceptions.GamePlayerCountInvalidException()

        players_by_id = {
            player.id: player
            for player, _ in players_info
        }

        completed_rounds = session.execute(
            select(GameRound).where(
                GameRound.game_session_id == game_session_id,
                GameRound.state == "Completed"
            ).order_by(
                GameRound.round_number.desc()
            )
        ).scalars().all()
        latest_round = completed_rounds[0] if completed_rounds else None
        previous_rounds = completed_rounds[1:]

        latest_result_rows = []
        if latest_round is not None:
            latest_result_rows = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == latest_round.id,
                    GameRoundResult.game_session_id == game_session_id,
                )
            ).scalars().all()
            if len(latest_result_rows) != len(players_info):
                raise exceptions.InvalidGameStateException()

        latest_results_by_player_id = {
            result.game_player_id: result
            for result in latest_result_rows
        }

        latest_completed_round: RoundResultView | None = None
        if latest_round is not None:
            if latest_round.ended_at is None:
                raise exceptions.InvalidGameStateException()

            player_views: list[PlayerRoundResultView] = []
            for player, username in players_info:
                result = latest_results_by_player_id.get(player.id)
                if result is None:
                    raise exceptions.InvalidGameStateException()
                player_views.append(
                    PlayerRoundResultView(
                        account_id=player.account_id,
                        username=username,
                        seat_index=player.seat_index,
                        final_hand_cards=[
                            RoundResultCardView(
                                position=card.get("position"),
                                value=card.get("value"),
                            )
                            for card in result.final_hand_values
                        ],
                        hand_sum=result.hand_sum,
                        round_score=result.round_score,
                        extra_penalty_points=result.extra_penalty_points,
                        is_cabo_caller=result.is_cabo_caller,
                        cabo_success=result.cabo_success,
                        is_kamikaze=result.is_kamikaze,
                        game_total_after=result.game_total_after,
                        reset_applied=result.reset_applied,
                    )
                )

            cabo_caller_account_id = None
            if latest_round.cabo_caller_game_player_id is not None:
                cabo_caller = players_by_id.get(
                    latest_round.cabo_caller_game_player_id
                )
                if cabo_caller is None:
                    raise exceptions.InvalidGameStateException()
                cabo_caller_account_id = cabo_caller.account_id

            latest_completed_round = RoundResultView(
                game_session_id=game_session_id,
                round_number=latest_round.round_number,
                completed_at=latest_round.ended_at,
                cabo_caller_account_id=cabo_caller_account_id,
                players=player_views,
            )

        previous_round_views: list[RoundResultSummaryView] = []
        if previous_rounds:
            previous_result_rows = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_session_id == game_session_id,
                    GameRoundResult.game_round_id.in_(
                        [round_.id for round_ in previous_rounds]
                    ),
                )
            ).scalars().all()
            results_by_round_id: dict[UUID, list[GameRoundResult]] = defaultdict(list)
            for result in previous_result_rows:
                results_by_round_id[result.game_round_id].append(result)

            for previous_round in previous_rounds:
                if previous_round.ended_at is None:
                    raise exceptions.InvalidGameStateException()
                round_results = results_by_round_id.get(
                    previous_round.id,
                    []
                )
                if len(round_results) != len(players_info):
                    raise exceptions.InvalidGameStateException()

                cabo_caller_account_id = None
                if previous_round.cabo_caller_game_player_id is not None:
                    cabo_caller = players_by_id.get(
                        previous_round.cabo_caller_game_player_id
                    )
                    if cabo_caller is None:
                        raise exceptions.InvalidGameStateException()
                    cabo_caller_account_id = cabo_caller.account_id

                round_player_summaries = [
                    RoundResultPlayerSummaryView(
                        account_id=players_by_id[result.game_player_id].account_id,
                        seat_index=players_by_id[result.game_player_id].seat_index,
                        round_score=result.round_score,
                    )
                    for result in sorted(
                        round_results,
                        key=lambda result: players_by_id[
                            result.game_player_id
                        ].seat_index
                    )
                ]
                previous_round_views.append(
                    RoundResultSummaryView(
                        round_number=previous_round.round_number,
                        completed_at=previous_round.ended_at,
                        cabo_caller_account_id=cabo_caller_account_id,
                        players=round_player_summaries,
                    )
                )

        active_round = session.execute(
            select(GameRound).where(
                GameRound.game_session_id == game_session_id,
                GameRound.state.in_(game_context.ACTIVE_ROUND_STATES)
            )
        ).scalar_one_or_none()

        winner_account_ids: list[UUID] = []
        if game_session.state == "Completed" and latest_round is not None:
            lowest_total = min(player.game_total for player, _ in players_info)
            total_candidate_ids = {
                player.id
                for player, _ in players_info
                if player.game_total == lowest_total
            }
            lowest_round_score = min(
                result.round_score
                for result in latest_result_rows
                if result.game_player_id in total_candidate_ids
            )
            winner_candidate_ids = {
                result.game_player_id
                for result in latest_result_rows
                if (result.game_player_id in total_candidate_ids and
                    result.round_score == lowest_round_score)
            }
            winner_account_ids = [
                player.account_id
                for player, _ in players_info
                if player.id in winner_candidate_ids
            ]

        result = GameResultView(
            game_session_id=game_session_id,
            state=game_session.state,
            completed_at=game_session.ended_at,
            active_round_number=(
                active_round.round_number
                if active_round is not None
                else None
            ),
            latest_completed_round=latest_completed_round,
            previous_rounds=previous_round_views,
            players=[
                GamePlayerProgressView(
                    account_id=player.account_id,
                    username=username,
                    seat_index=player.seat_index,
                    game_total=player.game_total,
                    score_reset_used=player.score_reset_used,
                )
                for player, username in players_info
            ],
            winner_account_ids=winner_account_ids,
            server_time=datetime.now(timezone.utc),
        )

        session.commit()
        return result
    except Exception:
        session.rollback()
        raise

def expire_initial_peek(
    session: Session,
    game_session_id: UUID
)->InitialPeekTimeoutResult:
    try:
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )
        game_round = (
            game_context.get_active_round(session, game_session_id)
            if game_session is not None
            else None
        )

        now = datetime.now(timezone.utc)

        if (game_session is None
            or game_session.ended_at is not None
            or game_session.state != "Playing"
            or game_round is None
            or game_round.state != "InitialReveal"
        ):
            result = InitialPeekTimeoutResult(status="NotApplicable")
        elif game_round.initial_peek_deadline_at is None:
            raise exceptions.InvalidGameStateException()
        elif game_round.initial_peek_deadline_at > now:
            result = InitialPeekTimeoutResult(status="NotDue")
        else:
            session.execute(
                update(GamePlayer).where(
                    GamePlayer.game_session_id == game_session_id,
                    GamePlayer.initial_peek_completed.is_(False)
                ).values(
                    initial_peek_completed=True
                )
            )

            _transition_to_player_turn(
                session,
                game_session,
                game_round
            )

            game_session.state_revision += 1
            result = InitialPeekTimeoutResult(status="Transitioned")

        session.commit()
        return result
    except Exception:
        session.rollback()
        raise

def expire_round_intermission(
    session: Session,
    game_session_id: UUID
)->RoundIntermissionTimeoutResult:
    try:
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )
        game_round = (
            game_context.get_active_round(session, game_session_id)
            if game_session is not None
            else None
        )

        now = datetime.now(timezone.utc)

        if (game_session is None
            or game_session.ended_at is not None
            or game_session.state != "Playing"
            or game_round is None
            or game_round.state != "RoundIntermission"
        ):
            result = RoundIntermissionTimeoutResult(
                status="NotApplicable"
            )
        elif game_round.ready_deadline_at is None:
            raise exceptions.InvalidGameStateException()
        elif game_round.ready_deadline_at > now:
            result = RoundIntermissionTimeoutResult(status="NotDue")
        else:
            game_settlement.start_round_from_intermission(
                session,
                game_session,
                game_round,
                now
            )

            game_session.state_revision += 1
            result = RoundIntermissionTimeoutResult(status="Transitioned")

        session.commit()
        return result
    except Exception:
        session.rollback()
        raise

def get_game_view(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->GameView:
    try:
        game_session, viewer, game_round = (
            game_context.get_locked_game_round_context(
                session,
                user_account,
                game_session_id
            )
        )

        if game_session.state != "Playing":
            raise exceptions.InvalidGameStateException()

        legacy_phase = ROUND_STATE_TO_LEGACY_PHASE.get(game_round.state)
        if legacy_phase is None:
            raise exceptions.InvalidGameStateException()

        players_info = session.execute(
            select(
                GamePlayer,
                UserAccount.username,
            ).join(
                UserAccount,
                GamePlayer.account_id == UserAccount.id
            ).where(
                GamePlayer.game_session_id == game_session_id
            ).order_by(
                GamePlayer.seat_index
            )
        ).all()

        if not 2 <= len(players_info) <= 4:
            raise exceptions.GamePlayerCountInvalidException()
        
        players_by_id = {
            player.id: player
            for player, _ in players_info
        }
        players_hand_cards = session.execute(
            select(
                GameCard,
                GamePlayer.id
            ).join(
                GamePlayer,
                GameCard.owner_game_player_id == GamePlayer.id
            ).where(
                GameCard.game_session_id == game_session_id,
                GameCard.game_round_id == game_round.id,
                GameCard.location == "Hand",
                GameCard.owner_game_player_id.in_(list(players_by_id.keys()))
            ).order_by(
                GameCard.position
            )
        ).all()

        hand_cards_by_playerid: dict[UUID, list[CardView]] = defaultdict(list)
        for game_card, player_id in players_hand_cards:
            game_card = (
                FaceUpCardView(
                    position=game_card.position,
                    face_up=True,
                    value=game_card.value
                )
                if game_card.face_up
                else
                FaceDownCardView(
                    position=game_card.position,
                    face_up=False
                )
            )
            hand_cards_by_playerid[player_id].append(game_card)

        players_views: list[GamePlayerView] = []
        for game_player, username in players_info:
            hand_cards = hand_cards_by_playerid.get(game_player.id, [])

            players_views.append(
                GamePlayerView(
                    account_id=game_player.account_id,
                    username=username,
                    seat_index=game_player.seat_index,
                    hand_cards=hand_cards,
                    initial_peek_completed=game_player.initial_peek_completed,
                    next_round_ready=game_player.next_round_ready,
                    initial_peek_confirmed_positions=[
                        game_card.position
                        for game_card, player_id in players_hand_cards
                        for card_id in [
                            game_player.initial_peek_1st_card_id,
                            game_player.initial_peek_2nd_card_id
                        ]
                        if (game_round.state == "InitialReveal"
                            and game_player.id == player_id
                            and card_id is not None
                            and game_card.id == card_id)
                    ]
                )
            )

        draw_pile_card_count = session.execute(
            select(func.count()).where(
                GameCard.game_session_id == game_session_id,
                GameCard.game_round_id == game_round.id,
                GameCard.location == "DrawPile"
            ).select_from(
                GameCard
            )
        ).scalar_one()
        draw_pile_view = DrawPileView(card_count=draw_pile_card_count)

        discard_top_card_value = session.execute(
            select(GameCard.value).where(
                GameCard.game_session_id == game_session_id,
                GameCard.game_round_id == game_round.id,
                GameCard.location == "DiscardPile"
            ).order_by(
                GameCard.position.desc()
            ).limit(1)
        ).scalar_one_or_none()
        discard_pile_count = session.execute(
            select(func.count()).where(
                GameCard.game_session_id == game_session_id,
                GameCard.game_round_id == game_round.id,
                GameCard.location == "DiscardPile"
            ).select_from(
                GameCard
            )
        ).scalar_one()

        discard_pile_view = DiscardPileView(
            card_count=discard_pile_count,
            top_card_value=discard_top_card_value
        )
        
        active_turn_view: ActiveTurnView | None = None
        active_ability_view: PublicAbilityView | None = None
        cabo_caller_account_id: UUID | None = None
        final_turns_remaining_account_ids: list[UUID] = []

        if game_round.cabo_caller_game_player_id is not None:
            cabo_caller = players_by_id.get(
                game_round.cabo_caller_game_player_id
            )
            if cabo_caller is None:
                raise exceptions.InvalidGameStateException()
            cabo_caller_account_id = cabo_caller.account_id

        if game_round.state == "FinalTurns":
            if game_round.cabo_caller_game_player_id is None:
                raise exceptions.InvalidGameStateException()

            completed_final_turn_player_ids = set(session.execute(
                select(GameTurn.game_player_id).where(
                    GameTurn.game_session_id == game_session_id,
                    GameTurn.game_round_id == game_round.id,
                    GameTurn.is_final_turn.is_(True),
                    GameTurn.state == "Completed",
                )
            ).scalars().all())
            final_turns_remaining_account_ids = [
                game_player.account_id
                for game_player, _ in players_info
                if (game_player.id != game_round.cabo_caller_game_player_id
                    and game_player.id not in completed_final_turn_player_ids)
            ]

        game_turn = session.execute(
            select(GameTurn).where(
                GameTurn.game_session_id==game_session_id,
                GameTurn.game_round_id==game_round.id,
                GameTurn.ended_at.is_(None)
            )
        ).scalar_one_or_none()

        if game_round.state == "InitialReveal":
            if game_turn is not None:
                raise exceptions.InvalidGameStateException()
            
            if game_round.initial_peek_deadline_at is None:
                raise exceptions.InvalidGameStateException()
        elif game_round.state == "RoundIntermission":
            if game_turn is not None:
                raise exceptions.InvalidGameStateException()

            if game_round.ready_deadline_at is None:
                raise exceptions.InvalidGameStateException()
        elif game_round.state in GAMEPLAY_ROUND_STATES:
            if game_turn is None:
                raise exceptions.InvalidGameStateException()

            acting_player = players_by_id.get(game_turn.game_player_id)
            if acting_player is None:
                raise exceptions.InvalidGameStateException()

            active_turn_view = ActiveTurnView(
                id=game_turn.id,
                turn_number=game_turn.turn_number,
                acting_account_id=acting_player.account_id,
                started_at=game_turn.started_at,
                deadline_at=game_turn.deadline_at
            )

            if game_turn.state == "AwaitingRevealConfirmation":
                ability = _get_active_game_turn_ability(
                    session,
                    game_turn.id
                )
                if (ability is None or
                    ability.game_session_id != game_session_id or
                    ability.game_round_id != game_round.id or
                    ability.ability_type not in ("Peek", "Spy") or
                    ability.confirmed_at is None or
                    ability.target_card_id is None):
                    raise exceptions.InvalidGameStateException()

                target_row = session.execute(
                    select(GameCard, GamePlayer).join(
                        GamePlayer,
                        GameCard.owner_game_player_id == GamePlayer.id
                    ).where(
                        GameCard.id == ability.target_card_id,
                        GameCard.game_session_id == game_session_id,
                        GameCard.game_round_id == game_round.id,
                        GameCard.location == "Hand",
                        GamePlayer.game_session_id == game_session_id
                    )
                ).one_or_none()
                if target_row is None:
                    raise exceptions.InvalidGameStateException()
                target_card, target_owner = target_row

                active_ability_view = PublicAbilityView(
                    ability_type=ability.ability_type,
                    target_owner_account_id=target_owner.account_id,
                    target_position=target_card.position
                )
        elif game_round.state == "Settling":
            if game_turn is not None:
                raise exceptions.InvalidGameStateException()
        else:
            raise exceptions.InvalidGameStateException()

        decision_context_view: DecisionContextView | None = None
        if (game_round.state in GAMEPLAY_ROUND_STATES
            and game_turn is not None
            and game_turn.game_player_id == viewer.id):
            # Same authorization and binding rules as GET /decision-context;
            # an inconsistent decision state leaves this None so the view
            # stays readable and the actor can still fetch the context.
            try:
                decision_context_view = _build_decision_context(
                    session,
                    game_session,
                    viewer,
                    game_round
                )
            except (exceptions.InvalidGameStateException,
                    exceptions.GameTurnTimeoutException,
                    exceptions.AbilityWindowExpiredException):
                decision_context_view = None

        game_view = GameView(
            id=game_session.id,
            room_id=game_session.room_id,
            state=game_session.state,
            phase=legacy_phase,
            viewer_account_id=viewer.account_id,
            players=players_views,
            draw_pile=draw_pile_view,
            discard_pile=discard_pile_view,
            active_turn=active_turn_view,
            active_ability=active_ability_view,
            cabo_caller_account_id=cabo_caller_account_id,
            final_turns_remaining_account_ids=(
                final_turns_remaining_account_ids
            ),
            initial_peek_deadline_at=(
                game_round.initial_peek_deadline_at
                if game_round.state == "InitialReveal"
                else None
            ),
            ready_deadline_at=(
                game_round.ready_deadline_at
                if game_round.state == "RoundIntermission"
                else None
            ),
            server_time=datetime.now(timezone.utc),
            schema_version=3,
            state_revision=game_session.state_revision,
            decision_context=decision_context_view
        )

        session.commit()

        return game_view
    except Exception:
        session.rollback()
        raise

def get_initial_peek_view(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->InitialPeekPrivateView:
    try:
        game_session, game_player, game_round = (
            game_context.get_locked_game_round_context(
                session,
                user_account,
                game_session_id
            )
        )

        if (game_session.state != "Playing" or 
            game_round.state != "InitialReveal"):
            raise exceptions.InvalidGameStateException()
        
        if game_player.initial_peek_completed:
            raise exceptions.InitialPeekCompletedException()
        
        if game_round.initial_peek_deadline_at is None:
            raise exceptions.InvalidGameStateException()
        
        confirmed_card_ids = [
            card_id
            for card_id in (
                game_player.initial_peek_1st_card_id,
                game_player.initial_peek_2nd_card_id
            )
            if card_id is not None
        ]

        confirmed_cards = session.execute(
            select(GameCard).where(
                GameCard.game_session_id == game_session_id,
                GameCard.game_round_id == game_round.id,
                GameCard.owner_game_player_id == game_player.id,
                GameCard.location == "Hand",
                GameCard.id.in_(confirmed_card_ids)
            ).order_by(
                GameCard.position
            )
        ).scalars().all()
        if len(confirmed_cards) != len(confirmed_card_ids):
            raise exceptions.InvalidGameStateException()
        
        now = datetime.now(timezone.utc)
        if game_round.initial_peek_deadline_at <= now:
            raise exceptions.InitialPeekExpiredException()
        
        result = InitialPeekPrivateView(
            game_session_id=game_session.id,
            account_id=user_account.id,
            revealed_cards=[
                InitialPeekCardView(
                    position=game_card.position,
                    value=game_card.value,
                )
                for game_card in confirmed_cards
            ],
            remaining_peek_count=2-len(confirmed_card_ids),
            deadline_at=game_round.initial_peek_deadline_at,
            server_time=now
        )
        session.commit()
        return result
    except Exception:
        session.rollback()
        raise

def verify_game_subscription_permission(
    session: Session,
    account_id: UUID,
    game_session_id: UUID
)->bool:
    authorized_account_id = session.execute(
        select(GamePlayer.account_id).join(
            GameSession,
            GamePlayer.game_session_id == GameSession.id,
        ).where(
            GamePlayer.game_session_id == game_session_id,
            GamePlayer.account_id == account_id,
            GameSession.state == "Playing",
        )
    ).scalar_one_or_none()
    return authorized_account_id is not None

def verify_game_ws_access(
    game_session_id: UUID,
    session_token: str
)->UUID|None:
    with Session(engine) as session:
        try:
            user = auth.get_authenticated_account(
                session,
                session_token
            )
        except (exceptions.InvalidCookieException,
                exceptions.HubUnavailableException):
            return None
        
        allowed = verify_game_subscription_permission(
            session,
            user.id,
            game_session_id
        )
        if not allowed:
            return None
        else:
            return user.id

def _get_active_game_turn(
    session: Session,
    game_session_id: UUID,
    game_round_id: UUID,
)->GameTurn | None:
    return session.execute(
        select(GameTurn).where(
            GameTurn.game_session_id == game_session_id,
            GameTurn.game_round_id == game_round_id,
            GameTurn.ended_at.is_(None)
        )
    ).scalar_one_or_none()

def _get_pending_main_card(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_turn: GameTurn,
)->GameCard:
    if game_turn.main_card_id is None:
        raise exceptions.InvalidGameStateException()

    main_card = session.execute(
        select(GameCard).where(
            GameCard.id == game_turn.main_card_id,
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "PendingAction"
        )
    ).scalar_one_or_none()
    if main_card is None:
        raise exceptions.InvalidGameStateException()

    return main_card

def _next_discard_pile_position(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
)->int:
    max_discard_position = session.execute(
        select(func.max(GameCard.position)).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "DiscardPile"
        )
    ).scalar_one_or_none()

    return (
        max_discard_position + 1
        if max_discard_position is not None
        else 0
    )

def _discard_pending_main_card(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_turn: GameTurn,
    main_card: GameCard,
    completed_at: datetime,
)->None:
    main_card.location = "DiscardPile"
    main_card.owner_game_player_id = None
    main_card.face_up = True
    main_card.position = _next_discard_pile_position(
        session,
        game_session,
        game_round
    )

    game_turn.state = "Completed"
    game_turn.ended_at = completed_at

def _replace_hand_card_with_pending_main_card(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_turn: GameTurn,
    old_card: GameCard,
    main_card: GameCard,
    completed_at: datetime,
)->None:
    new_owner_game_player_id = old_card.owner_game_player_id
    if new_owner_game_player_id is None:
        raise exceptions.InvalidGameStateException()

    hand_position = old_card.position

    old_card.location = "DiscardPile"
    old_card.owner_game_player_id = None
    old_card.face_up = True
    old_card.position = _next_discard_pile_position(
        session,
        game_session,
        game_round
    )

    main_card.location = "Hand"
    main_card.owner_game_player_id = new_owner_game_player_id
    main_card.face_up = (game_turn.main_card_source == "DiscardPile")
    main_card.position = hand_position

    game_turn.state = "Completed"
    game_turn.ended_at = completed_at

def _get_game_turn_replace(
    session: Session,
    game_turn_id: UUID,
)->GameTurnReplace | None:
    return session.execute(
        select(GameTurnReplace).where(
            GameTurnReplace.game_turn_id == game_turn_id
        )
    ).scalar_one_or_none()

def _get_player_hand_cards(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_player: GamePlayer,
)->list[GameCard]:
    return session.execute(
        select(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.owner_game_player_id == game_player.id,
            GameCard.location == "Hand"
        ).order_by(
            GameCard.position
        )
    ).scalars().all()

def _get_active_game_turn_ability(
    session: Session,
    game_turn_id: UUID,
)->GameTurnAbility | None:
    return session.execute(
        select(GameTurnAbility).where(
            GameTurnAbility.game_turn_id == game_turn_id,
            GameTurnAbility.ended_at.is_(None)
        )
    ).scalar_one_or_none()

def _get_ability_deadline(
    now: datetime,
    game_turn: GameTurn,
    ability_type: str,
)->datetime:
    if ability_type in ("Peek", "Spy"):
        return min(
            now + timedelta(seconds=PEEK_SPY_DURATION_SECONDS),
            game_turn.deadline_at
        )
    return game_turn.deadline_at

def _get_hand_cards_with_players(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
)->list[tuple[GameCard, GamePlayer]]:
    rows = session.execute(
        select(GameCard, GamePlayer).join(
            GamePlayer,
            GameCard.owner_game_player_id == GamePlayer.id
        ).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "Hand",
            GamePlayer.game_session_id == game_session.id
        ).order_by(
            GamePlayer.seat_index,
            GameCard.position
        )
    ).all()
    return [
        (game_card, game_player)
        for game_card, game_player in rows
    ]

def _get_game_player_by_account_id(
    session: Session,
    game_session: GameSession,
    account_id: UUID,
)->GamePlayer | None:
    return session.execute(
        select(GamePlayer).where(
            GamePlayer.game_session_id == game_session.id,
            GamePlayer.account_id == account_id
        )
    ).scalar_one_or_none()

def _get_hand_card_at_position(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_player: GamePlayer,
    position: int,
)->GameCard | None:
    return session.execute(
        select(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.owner_game_player_id == game_player.id,
            GameCard.location == "Hand",
            GameCard.position == position
        )
    ).scalar_one_or_none()

def _get_top_discard_card(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
)->GameCard | None:
    return session.execute(
        select(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "DiscardPile"
        ).order_by(
            GameCard.position.desc()
        ).limit(1)
    ).scalar_one_or_none()

def _has_legal_ability_target(
    hand_cards_with_players: list[tuple[GameCard, GamePlayer]],
    actor_player_id: UUID,
    ability_type: str,
)->bool:
    own_cards = [
        game_card
        for game_card, game_player in hand_cards_with_players
        if game_player.id == actor_player_id
    ]
    other_cards = [
        game_card
        for game_card, game_player in hand_cards_with_players
        if game_player.id != actor_player_id
    ]

    if ability_type == "Peek":
        return any(not game_card.face_up for game_card in own_cards)
    if ability_type == "Spy":
        return any(not game_card.face_up for game_card in other_cards)
    if ability_type == "Swap":
        return bool(own_cards) and bool(other_cards)
    return False

def _build_ability_target_views(
    hand_cards_with_players: list[tuple[GameCard, GamePlayer]],
    actor_player_id: UUID,
)->tuple[
    list[DecisionTargetView],
    list[DecisionTargetView],
    list[DecisionTargetView],
    list[DecisionTargetView],
]:
    def target_view(
        game_card: GameCard,
        game_player: GamePlayer,
    )->DecisionTargetView:
        return DecisionTargetView(
            owner_account_id=game_player.account_id,
            position=game_card.position,
            face_up=game_card.face_up
        )

    peek_candidates = [
        target_view(game_card, game_player)
        for game_card, game_player in hand_cards_with_players
        if (game_player.id == actor_player_id and not game_card.face_up)
    ]
    spy_candidates = [
        target_view(game_card, game_player)
        for game_card, game_player in hand_cards_with_players
        if (game_player.id != actor_player_id and not game_card.face_up)
    ]
    swap_own_candidates = [
        target_view(game_card, game_player)
        for game_card, game_player in hand_cards_with_players
        if game_player.id == actor_player_id
    ]
    swap_other_candidates = [
        target_view(game_card, game_player)
        for game_card, game_player in hand_cards_with_players
        if game_player.id != actor_player_id
    ]
    return (
        peek_candidates,
        spy_candidates,
        swap_own_candidates,
        swap_other_candidates
    )

def _can_undo_ability_discard(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_turn: GameTurn,
    ability: GameTurnAbility,
    now: datetime,
)->bool:
    if (ability.ability_type not in ("Peek", "Spy") or
        ability.confirmed_at is not None or
        ability.target_card_id is not None or
        ability.ability_deadline_at <= now or
        game_turn.deadline_at <= now or
        game_turn.main_card_id != ability.source_card_id or
        game_turn.main_card_source != "DrawPile"):
        return False

    has_undone_ability = session.execute(
        select(
            exists().where(
                GameTurnAbility.game_turn_id == game_turn.id,
                GameTurnAbility.undone_at.is_not(None)
            )
        )
    ).scalar_one()
    if has_undone_ability:
        return False

    source_card = session.execute(
        select(GameCard).where(
            GameCard.id == ability.source_card_id,
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "DiscardPile"
        )
    ).scalar_one_or_none()
    if source_card is None:
        return False

    top_discard_card = _get_top_discard_card(
        session,
        game_session,
        game_round
    )
    return (
        top_discard_card is not None and
        top_discard_card.id == ability.source_card_id
    )

def _load_selected_replace_cards(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_player: GamePlayer,
    replace: GameTurnReplace,
)->list[GameCard]:
    try:
        selected_ids = [
            UUID(str(card_id))
            for card_id in replace.selected_card_ids
        ]
    except (TypeError, ValueError) as exc:
        raise exceptions.InvalidGameStateException() from exc

    if len(selected_ids) < 2 or len(set(selected_ids)) != len(selected_ids):
        raise exceptions.InvalidGameStateException()

    selected_cards = session.execute(
        select(GameCard).where(
            GameCard.id.in_(selected_ids),
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.owner_game_player_id == game_player.id,
            GameCard.location == "Hand"
        )
    ).scalars().all()
    if len(selected_cards) != len(selected_ids):
        raise exceptions.InvalidGameStateException()

    return sorted(selected_cards, key=lambda card: card.position)

def _insert_hand_card_at_side(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_player: GamePlayer,
    game_card: GameCard,
    side: str,
    face_up: bool,
)->None:
    hand_cards = _get_player_hand_cards(
        session,
        game_session,
        game_round,
        game_player
    )

    if side == "Left":
        ordered_cards = [game_card] + hand_cards
    elif side == "Right":
        ordered_cards = hand_cards + [game_card]
    else:
        raise RuntimeError("Invalid replacement placement side")

    game_card.location = "Hand"
    game_card.owner_game_player_id = game_player.id
    game_card.face_up = face_up

    for position, hand_card in enumerate(ordered_cards):
        hand_card.position = position

def _mark_turn_completed(
    game_turn: GameTurn,
    completed_at: datetime,
)->None:
    game_turn.state = "Completed"
    game_turn.ended_at = completed_at

def _commit_multi_replace_success(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_player: GamePlayer,
    game_turn: GameTurn,
    replace: GameTurnReplace,
    selected_cards: list[GameCard],
    main_card: GameCard,
    completed_at: datetime,
)->None:
    chosen_position = replace.new_card_position
    if (chosen_position is None or
        chosen_position not in {
            card.position
            for card in selected_cards
        }):
        raise RuntimeError("Replacement position is not a selected old card")

    selected_card_ids = {
        card.id
        for card in selected_cards
    }
    hand_cards = _get_player_hand_cards(
        session,
        game_session,
        game_round,
        game_player
    )
    ordered_cards = [
        (card.position, card)
        for card in hand_cards
        if card.id not in selected_card_ids
    ]
    ordered_cards.append((chosen_position, main_card))
    ordered_cards.sort(key=lambda item: item[0])

    discard_position = _next_discard_pile_position(
        session,
        game_session,
        game_round
    )
    for old_card in selected_cards:
        old_card.location = "DiscardPile"
        old_card.owner_game_player_id = None
        old_card.face_up = True
        old_card.position = discard_position
        discard_position += 1

    main_card.location = "Hand"
    main_card.owner_game_player_id = game_player.id
    main_card.face_up = (game_turn.main_card_source == "DiscardPile")

    for position, (_, hand_card) in enumerate(ordered_cards):
        hand_card.position = position

    replace.committed_at = completed_at
    _mark_turn_completed(game_turn, completed_at)

def _commit_multi_replace_mismatch(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_player: GamePlayer,
    game_turn: GameTurn,
    replace: GameTurnReplace,
    selected_cards: list[GameCard],
    main_card: GameCard,
    completed_at: datetime,
)->None:
    if replace.main_card_side not in ("Left", "Right"):
        raise RuntimeError("Replacement main card side is not resolved")

    penalty_card: GameCard | None = None
    if len(selected_cards) >= 3:
        if replace.penalty_card_id is None:
            raise RuntimeError("Mismatched replacement has no penalty card")
        if replace.penalty_card_side not in ("Left", "Right"):
            raise RuntimeError("Replacement penalty card side is not resolved")

        penalty_card = session.get(
            GameCard,
            replace.penalty_card_id
        )
        if (penalty_card is None or
            penalty_card.game_session_id != game_session.id or
            penalty_card.game_round_id != game_round.id or
            penalty_card.location != "DrawPile"):
            raise RuntimeError("Replacement penalty card is not available")
    elif replace.penalty_card_id is not None:
        raise RuntimeError("Two-card mismatch cannot have a penalty card")

    for old_card in selected_cards:
        old_card.face_up = True

    _insert_hand_card_at_side(
        session,
        game_session,
        game_round,
        game_player,
        main_card,
        replace.main_card_side,
        face_up=(game_turn.main_card_source == "DiscardPile")
    )

    if penalty_card is not None:
        _insert_hand_card_at_side(
            session,
            game_session,
            game_round,
            game_player,
            penalty_card,
            replace.penalty_card_side,
            face_up=False
        )

    replace.committed_at = completed_at
    _mark_turn_completed(game_turn, completed_at)

def _commit_multi_replace_last_main_penalty(
    session: Session,
    game_session: GameSession,
    game_round: GameRound,
    game_turn: GameTurn,
    replace: GameTurnReplace,
    selected_cards: list[GameCard],
    main_card: GameCard,
    completed_at: datetime,
)->None:
    for old_card in selected_cards:
        old_card.face_up = True

    main_card.location = "DiscardPile"
    main_card.owner_game_player_id = None
    main_card.face_up = True
    main_card.position = _next_discard_pile_position(
        session,
        game_session,
        game_round
    )

    game_turn.extra_penalty_points = 10
    replace.committed_at = completed_at
    _mark_turn_completed(game_turn, completed_at)

def apply_multi_card_replace(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    positions: list[int],
)->GameTurn:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()
    _ensure_gameplay_round(game_round)

    game_turn = _get_active_game_turn(
        session,
        game_session.id,
        game_round.id
    )
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state != "AwaitingCardDecision":
        raise exceptions.GameTurnStateErrorException()

    now = datetime.now(timezone.utc)
    if game_turn.deadline_at <= now:
        raise exceptions.GameTurnTimeoutException()
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()

    target_positions = sorted(positions)
    if (len(target_positions) < 2 or
        len(target_positions) > 4 or
        len(set(target_positions)) != len(target_positions)):
        raise exceptions.InvalidReplaceTargetsException()

    hand_cards = session.execute(
        select(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.owner_game_player_id == game_player.id,
            GameCard.location == "Hand",
            GameCard.position.in_(target_positions)
        ).order_by(
            GameCard.position
        )
    ).scalars().all()
    if len(hand_cards) != len(target_positions):
        raise exceptions.InvalidReplaceTargetsException()

    main_card = _get_pending_main_card(
        session,
        game_session,
        game_round,
        game_turn
    )

    outcome = (
        "Success"
        if len({card.value for card in hand_cards}) == 1
        else "Mismatch"
    )
    draw_pile_count = session.execute(
        select(func.count()).select_from(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "DrawPile"
        )
    ).scalar_one()

    is_last_main_penalty = (
        outcome == "Mismatch" and
        len(hand_cards) >= 3 and
        game_turn.main_card_source == "DrawPile" and
        draw_pile_count == 0
    )

    penalty_card: GameCard | None = None
    if (outcome == "Mismatch" and
        len(hand_cards) >= 3 and
        not is_last_main_penalty):
        penalty_card = session.execute(
            select(GameCard).where(
                GameCard.game_session_id == game_session.id,
                GameCard.game_round_id == game_round.id,
                GameCard.location == "DrawPile"
            ).order_by(
                GameCard.position
            ).limit(1)
        ).scalar_one_or_none()
        if penalty_card is None:
            raise exceptions.DrawPileExhaustedException()

    replace = GameTurnReplace(
        game_turn_id=game_turn.id,
        game_session_id=game_session.id,
        game_round_id=game_round.id,
        main_card_id=main_card.id,
        selected_card_ids=[
            str(card.id)
            for card in hand_cards
        ],
        outcome=outcome,
    )
    session.add(replace)

    if is_last_main_penalty:
        _commit_multi_replace_last_main_penalty(
            session,
            game_session,
            game_round,
            game_turn,
            replace,
            hand_cards,
            main_card,
            now
        )
    else:
        if penalty_card is not None:
            # Reserve the penalty card without moving it yet: changing its
            # location now would leak the frozen mismatch through the public
            # DrawPile count before the replacement is committed.
            replace.penalty_card_id = penalty_card.id

        game_turn.state = "AwaitingPlacement"

    game_session.state_revision += 1

    session.flush()
    return game_turn

def apply_complete_replace_placement(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    decision_token: UUID,
    choice: dict,
)->GameTurn:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()
    _ensure_gameplay_round(game_round)

    game_turn = _get_active_game_turn(
        session,
        game_session.id,
        game_round.id
    )
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state != "AwaitingPlacement":
        raise exceptions.GameTurnStateErrorException()

    now = datetime.now(timezone.utc)
    if game_turn.deadline_at <= now:
        raise exceptions.GameTurnTimeoutException()
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()

    replace = _get_game_turn_replace(session, game_turn.id)
    if (replace is None or
        replace.game_session_id != game_session.id or
        replace.game_round_id != game_round.id or
        replace.committed_at is not None):
        raise exceptions.InvalidGameStateException()
    if replace.decision_token != decision_token:
        raise exceptions.ReplaceDecisionTokenMismatchException()

    selected_cards = _load_selected_replace_cards(
        session,
        game_session,
        game_round,
        game_player,
        replace
    )
    main_card = _get_pending_main_card(
        session,
        game_session,
        game_round,
        game_turn
    )

    choice_kind = choice.get("kind")

    if replace.outcome == "Success":
        if (choice_kind != "NewCardPosition" or
            replace.new_card_position is not None):
            raise exceptions.InvalidReplacePlacementException()

        position = choice.get("position")
        selected_positions = {
            card.position
            for card in selected_cards
        }
        if position not in selected_positions:
            raise exceptions.InvalidReplacePlacementException()

        replace.new_card_position = position
        _commit_multi_replace_success(
            session,
            game_session,
            game_round,
            game_player,
            game_turn,
            replace,
            selected_cards,
            main_card,
            now
        )
    else:
        if choice_kind == "MainCardSide":
            if replace.main_card_side is not None:
                raise exceptions.InvalidReplacePlacementException()
            if (len(selected_cards) >= 3 and
                replace.penalty_card_id is None):
                raise exceptions.InvalidGameStateException()

            replace.main_card_side = choice.get("side")
            if len(selected_cards) >= 3:
                replace.decision_token = uuid4()
            else:
                _commit_multi_replace_mismatch(
                    session,
                    game_session,
                    game_round,
                    game_player,
                    game_turn,
                    replace,
                    selected_cards,
                    main_card,
                    now
                )
        elif choice_kind == "PenaltyCardSide":
            if (len(selected_cards) < 3 or
                replace.main_card_side is None or
                replace.penalty_card_side is not None or
                replace.penalty_card_id is None):
                raise exceptions.InvalidReplacePlacementException()

            replace.penalty_card_side = choice.get("side")
            _commit_multi_replace_mismatch(
                session,
                game_session,
                game_round,
                game_player,
                game_turn,
                replace,
                selected_cards,
                main_card,
                now
            )
        else:
            raise exceptions.InvalidReplacePlacementException()

    game_session.state_revision += 1

    session.flush()
    return game_turn

def apply_draw_from_drawpile(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->DrawPilePrivateView:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()
    _ensure_gameplay_round(game_round)

    game_turn = session.execute(
        select(GameTurn).where(
            GameTurn.game_session_id == game_session.id,
            GameTurn.game_round_id == game_round.id,
            GameTurn.ended_at.is_(None)
        )
    ).scalar_one_or_none()
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state != "AwaitingAction":
        raise exceptions.GameTurnStateErrorException()
    if game_turn.deadline_at <= datetime.now(timezone.utc):
        raise exceptions.GameTurnTimeoutException()
    
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()
    
    draw_card = session.execute(
        select(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "DrawPile"
        ).order_by(
            GameCard.position
        ).limit(1)
    ).scalar_one_or_none()
    if draw_card is None:
        raise exceptions.DrawPileExhaustedException()
    
    draw_card.location = "PendingAction"
    game_turn.main_card_id = draw_card.id
    game_turn.main_card_source = "DrawPile"
    game_turn.state = "AwaitingCardDecision"
    game_session.state_revision += 1

    result = DrawPilePrivateView(value=draw_card.value)

    session.flush()
    return result

def draw_from_drawpile(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->DrawPilePrivateView:
    try:
        result = apply_draw_from_drawpile(
            session,
            user_account,
            game_session_id
        )

        session.commit()
        return result
    except Exception:
        session.rollback()
        raise

def get_current_action_private_view(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->DrawPilePrivateView:
    try:
        game_session, game_player, game_round = (
            game_context.get_locked_game_round_context(
                session,
                user_account,
                game_session_id
            )
        )

        if game_session.state != "Playing":
            raise exceptions.InvalidGameStateException()
        _ensure_gameplay_round(game_round)

        game_turn = session.execute(
            select(GameTurn).where(
                GameTurn.game_session_id == game_session.id,
                GameTurn.game_round_id == game_round.id,
                GameTurn.ended_at.is_(None)
            )
        ).scalar_one_or_none()
        if game_turn is None:
            raise exceptions.GameNotAccessibleException()
        if game_turn.state != "AwaitingCardDecision":
            raise exceptions.GameTurnStateErrorException()
        if game_turn.deadline_at <= datetime.now(timezone.utc):
            raise exceptions.GameTurnTimeoutException()
        if (game_turn.main_card_id is None or
            game_turn.main_card_source is None or
            game_turn.main_card_source != "DrawPile"):
            raise exceptions.InvalidGameStateException()
        if game_turn.game_player_id != game_player.id:
            raise exceptions.RequesterWrongException()
        
        game_card = session.execute(
            select(GameCard).where(
                GameCard.id == game_turn.main_card_id,
                GameCard.game_session_id == game_session_id,
                GameCard.game_round_id == game_round.id,
                GameCard.location == "PendingAction"
            )
        ).scalar_one_or_none()
        if game_card is None:
            raise exceptions.InvalidGameStateException()

        result = DrawPilePrivateView(value=game_card.value)

        session.commit()
        return result 
    except Exception:
        session.rollback()
        raise

def apply_take_from_discardpile(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->TakeFromDiscardPileResult:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()
    _ensure_gameplay_round(game_round)

    game_turn = session.execute(
        select(GameTurn).where(
            GameTurn.game_session_id == game_session.id,
            GameTurn.game_round_id == game_round.id,
            GameTurn.ended_at.is_(None)
        )
    ).scalar_one_or_none()
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state != "AwaitingAction":
        raise exceptions.GameTurnStateErrorException()
    if game_turn.deadline_at <= datetime.now(timezone.utc):
        raise exceptions.GameTurnTimeoutException()
    
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()
    
    discard_card = session.execute(
        select(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "DiscardPile"
        ).order_by(
            GameCard.position.desc()
        ).limit(1)
    ).scalar_one_or_none()
    if discard_card is None:
        raise exceptions.NoDiscardPileException()
    
    discard_card.location = "PendingAction"
    game_turn.main_card_id = discard_card.id
    game_turn.main_card_source = "DiscardPile"
    game_turn.state = "AwaitingCardDecision"
    game_session.state_revision += 1

    result = TakeFromDiscardPileResult(value=discard_card.value)

    session.flush()
    return result

def apply_single_card_replace(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    position: int,
)->GameTurn:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()
    _ensure_gameplay_round(game_round)

    game_turn = session.execute(
        select(GameTurn).where(
            GameTurn.game_session_id == game_session.id,
            GameTurn.game_round_id == game_round.id,
            GameTurn.ended_at.is_(None)
        )
    ).scalar_one_or_none()
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state != "AwaitingCardDecision":
        raise exceptions.GameTurnStateErrorException()
    if game_turn.deadline_at <= datetime.now(timezone.utc):
        raise exceptions.GameTurnTimeoutException()
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()
    if (game_turn.main_card_id is None or
        game_turn.main_card_source is None or
        game_turn.main_card_source not in ("DrawPile", "DiscardPile")):
        raise exceptions.InvalidGameStateException()
    
    main_card = session.execute(
        select(GameCard).where(
            GameCard.id == game_turn.main_card_id,
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "PendingAction"
        )
    ).scalar_one_or_none()
    if main_card is None:
        raise exceptions.InvalidGameStateException()

    old_card = session.execute(
        select(GameCard).where(
            GameCard.owner_game_player_id == game_player.id,
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.position == position,
            GameCard.location == "Hand"
        )
    ).scalar_one_or_none()
    if old_card is None:
        raise exceptions.InvalidReplaceTargetException()

    _replace_hand_card_with_pending_main_card(
        session,
        game_session,
        game_round,
        game_turn,
        old_card,
        main_card,
        datetime.now(timezone.utc)
    )

    game_session.state_revision += 1

    session.flush()
    return game_turn

def apply_call_cabo(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->GameTurn:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()

    if game_round.state == "RoundIntermission":
        raise exceptions.RoundIntermissionException()

    if (game_round.state == "FinalTurns" or
        game_round.cabo_caller_game_player_id is not None):
        raise exceptions.CaboAlreadyCalledException()

    if game_round.state != "Playing":
        raise exceptions.CaboNotAllowedException()

    game_turn = _get_active_game_turn(
        session,
        game_session.id,
        game_round.id
    )
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state != "AwaitingAction":
        raise exceptions.CaboNotAllowedException()

    now = datetime.now(timezone.utc)
    if game_turn.deadline_at <= now:
        raise exceptions.GameTurnTimeoutException()
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()

    game_round.cabo_caller_game_player_id = game_player.id
    _mark_turn_completed(game_turn, now)

    game_session.state_revision += 1

    session.flush()
    return game_turn

def apply_discard_draw_pile_card(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->GameTurn:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()
    _ensure_gameplay_round(game_round)

    game_turn = _get_active_game_turn(
        session,
        game_session.id,
        game_round.id
    )
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state != "AwaitingCardDecision":
        raise exceptions.GameTurnStateErrorException()

    now = datetime.now(timezone.utc)
    if game_turn.deadline_at <= now:
        raise exceptions.GameTurnTimeoutException()
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()
    if (game_turn.main_card_source is None or
        game_turn.main_card_source not in ("DrawPile", "DiscardPile")):
        raise exceptions.InvalidGameStateException()
    if game_turn.main_card_source != "DrawPile":
        raise exceptions.InvalidDiscardSourceException()

    main_card = _get_pending_main_card(
        session,
        game_session,
        game_round,
        game_turn
    )

    _discard_pending_main_card(
        session,
        game_session,
        game_round,
        game_turn,
        main_card,
        now
    )

    game_session.state_revision += 1

    session.flush()
    return game_turn

def apply_discard_draw_pile_card_with_ability(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    ability_type: str,
)->GameTurn:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()
    _ensure_gameplay_round(game_round)

    game_turn = _get_active_game_turn(
        session,
        game_session.id,
        game_round.id
    )
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state != "AwaitingCardDecision":
        raise exceptions.GameTurnStateErrorException()

    now = datetime.now(timezone.utc)
    if game_turn.deadline_at <= now:
        raise exceptions.GameTurnTimeoutException()
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()
    if (game_turn.main_card_source is None or
        game_turn.main_card_source not in ("DrawPile", "DiscardPile")):
        raise exceptions.InvalidGameStateException()
    if game_turn.main_card_source != "DrawPile":
        raise exceptions.InvalidDiscardSourceException()

    main_card = _get_pending_main_card(
        session,
        game_session,
        game_round,
        game_turn
    )
    if ABILITY_BY_CARD_VALUE.get(main_card.value) != ability_type:
        raise exceptions.InvalidAbilityCardException()

    hand_cards_with_players = _get_hand_cards_with_players(
        session,
        game_session,
        game_round
    )
    if not _has_legal_ability_target(
        hand_cards_with_players,
        game_player.id,
        ability_type
    ):
        raise exceptions.NoLegalAbilityTargetException()

    last_sequence = session.execute(
        select(func.max(GameTurnAbility.sequence)).where(
            GameTurnAbility.game_turn_id == game_turn.id
        )
    ).scalar_one_or_none()

    ability = GameTurnAbility(
        game_turn_id=game_turn.id,
        game_session_id=game_session.id,
        game_round_id=game_round.id,
        sequence=(last_sequence or 0) + 1,
        ability_type=ability_type,
        source_card_id=main_card.id,
        decision_token=uuid4(),
        ability_deadline_at=_get_ability_deadline(
            now,
            game_turn,
            ability_type
        ),
    )
    session.add(ability)

    main_card.location = "DiscardPile"
    main_card.owner_game_player_id = None
    main_card.face_up = True
    main_card.position = _next_discard_pile_position(
        session,
        game_session,
        game_round
    )

    game_turn.state = "AwaitingAbilityTarget"
    game_session.state_revision += 1

    session.flush()
    return game_turn

def apply_confirm_ability_target(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    decision_token: UUID,
    target: dict,
)->GameTurn:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()
    _ensure_gameplay_round(game_round)

    game_turn = _get_active_game_turn(
        session,
        game_session.id,
        game_round.id
    )
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state != "AwaitingAbilityTarget":
        raise exceptions.GameTurnStateErrorException()

    now = datetime.now(timezone.utc)
    if game_turn.deadline_at <= now:
        raise exceptions.GameTurnTimeoutException()
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()

    ability = _get_active_game_turn_ability(session, game_turn.id)
    if (ability is None or
        ability.game_session_id != game_session.id or
        ability.game_round_id != game_round.id):
        raise exceptions.InvalidGameStateException()
    if ability.decision_token != decision_token:
        raise exceptions.AbilityDecisionTokenMismatchException()
    if ability.ability_deadline_at <= now:
        raise exceptions.AbilityWindowExpiredException()

    target_kind = target.get("kind")

    if ability.ability_type == "Peek":
        if target_kind != "PeekTarget":
            raise exceptions.InvalidAbilityTargetException()

        target_card = _get_hand_card_at_position(
            session,
            game_session,
            game_round,
            game_player,
            target.get("position")
        )
        if target_card is None or target_card.face_up:
            raise exceptions.InvalidAbilityTargetException()

        ability.target_card_id = target_card.id
        ability.confirmed_at = now
        game_turn.state = "AwaitingRevealConfirmation"

    elif ability.ability_type == "Spy":
        if target_kind != "SpyTarget":
            raise exceptions.InvalidAbilityTargetException()

        try:
            owner_account_id = UUID(str(target.get("owner_account_id")))
        except (TypeError, ValueError) as exc:
            raise exceptions.InvalidAbilityTargetException() from exc
        target_owner = _get_game_player_by_account_id(
            session,
            game_session,
            owner_account_id
        )
        if (target_owner is None or
            target_owner.id == game_player.id):
            raise exceptions.InvalidAbilityTargetException()

        target_card = _get_hand_card_at_position(
            session,
            game_session,
            game_round,
            target_owner,
            target.get("position")
        )
        if target_card is None or target_card.face_up:
            raise exceptions.InvalidAbilityTargetException()

        ability.target_card_id = target_card.id
        ability.confirmed_at = now
        game_turn.state = "AwaitingRevealConfirmation"

    elif ability.ability_type == "Swap":
        if target_kind != "SwapTargets":
            raise exceptions.InvalidAbilityTargetException()

        own_card = _get_hand_card_at_position(
            session,
            game_session,
            game_round,
            game_player,
            target.get("own_position")
        )
        try:
            other_owner_account_id = UUID(
                str(target.get("other_owner_account_id"))
            )
        except (TypeError, ValueError) as exc:
            raise exceptions.InvalidAbilityTargetException() from exc
        other_player = _get_game_player_by_account_id(
            session,
            game_session,
            other_owner_account_id
        )
        if (own_card is None or
            other_player is None or
            other_player.id == game_player.id):
            raise exceptions.InvalidAbilityTargetException()

        other_card = _get_hand_card_at_position(
            session,
            game_session,
            game_round,
            other_player,
            target.get("other_position")
        )
        if other_card is None or other_card.id == own_card.id:
            raise exceptions.InvalidAbilityTargetException()

        own_owner_id = own_card.owner_game_player_id
        own_position = own_card.position
        own_card.owner_game_player_id = other_card.owner_game_player_id
        own_card.position = other_card.position
        other_card.owner_game_player_id = own_owner_id
        other_card.position = own_position

        ability.target_card_id = own_card.id
        ability.secondary_target_card_id = other_card.id
        ability.confirmed_at = now
        ability.ended_at = now
        _mark_turn_completed(game_turn, now)

    else:
        raise exceptions.InvalidGameStateException()

    game_session.state_revision += 1

    session.flush()
    return game_turn

def apply_end_ability(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    decision_token: UUID,
)->GameTurn:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()
    _ensure_gameplay_round(game_round)

    game_turn = _get_active_game_turn(
        session,
        game_session.id,
        game_round.id
    )
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state not in (
        "AwaitingAbilityTarget",
        "AwaitingRevealConfirmation"
    ):
        raise exceptions.GameTurnStateErrorException()

    now = datetime.now(timezone.utc)
    if game_turn.deadline_at <= now:
        raise exceptions.GameTurnTimeoutException()
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()

    ability = _get_active_game_turn_ability(session, game_turn.id)
    if (ability is None or
        ability.game_session_id != game_session.id or
        ability.game_round_id != game_round.id):
        raise exceptions.InvalidGameStateException()
    if ability.decision_token != decision_token:
        raise exceptions.AbilityDecisionTokenMismatchException()
    if ability.ability_deadline_at <= now:
        raise exceptions.AbilityWindowExpiredException()

    ability.ended_at = now
    _mark_turn_completed(game_turn, now)

    game_session.state_revision += 1

    session.flush()
    return game_turn

def apply_undo_ability_discard(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    decision_token: UUID,
)->GameTurn:
    game_session, game_player, game_round = (
        game_context.get_locked_game_round_context(
            session,
            user_account,
            game_session_id
        )
    )

    if game_session.state != "Playing":
        raise exceptions.InvalidGameStateException()
    _ensure_gameplay_round(game_round)

    game_turn = _get_active_game_turn(
        session,
        game_session.id,
        game_round.id
    )
    if game_turn is None:
        raise exceptions.GameNotAccessibleException()
    if game_turn.state not in (
        "AwaitingAbilityTarget",
        "AwaitingRevealConfirmation"
    ):
        raise exceptions.GameTurnStateErrorException()

    now = datetime.now(timezone.utc)
    if game_turn.deadline_at <= now:
        raise exceptions.GameTurnTimeoutException()
    if game_turn.game_player_id != game_player.id:
        raise exceptions.RequesterWrongException()

    ability = _get_active_game_turn_ability(session, game_turn.id)
    if (ability is None or
        ability.game_session_id != game_session.id or
        ability.game_round_id != game_round.id):
        raise exceptions.InvalidGameStateException()
    if ability.decision_token != decision_token:
        raise exceptions.AbilityDecisionTokenMismatchException()
    if ability.ability_deadline_at <= now:
        raise exceptions.AbilityWindowExpiredException()
    if (ability.ability_type not in ("Peek", "Spy") or
        ability.confirmed_at is not None or
        ability.target_card_id is not None):
        raise exceptions.AbilityUndoNotAllowedException()
    if game_turn.state != "AwaitingAbilityTarget":
        raise exceptions.AbilityUndoNotAllowedException()

    has_undone_ability = session.execute(
        select(
            exists().where(
                GameTurnAbility.game_turn_id == game_turn.id,
                GameTurnAbility.undone_at.is_not(None)
            )
        )
    ).scalar_one()
    if has_undone_ability:
        raise exceptions.AbilityUndoNotAllowedException()

    if (game_turn.main_card_id != ability.source_card_id or
        game_turn.main_card_source != "DrawPile"):
        raise exceptions.InvalidGameStateException()

    source_card = session.execute(
        select(GameCard).where(
            GameCard.id == ability.source_card_id,
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.location == "DiscardPile"
        )
    ).scalar_one_or_none()
    if source_card is None:
        raise exceptions.AbilityUndoDiscardChangedException()

    top_discard_card = _get_top_discard_card(
        session,
        game_session,
        game_round
    )
    if (top_discard_card is None or
        top_discard_card.id != ability.source_card_id):
        raise exceptions.AbilityUndoDiscardChangedException()

    source_card.location = "PendingAction"
    source_card.owner_game_player_id = None
    source_card.face_up = False
    source_card.position = 0

    ability.ended_at = now
    ability.undone_at = now
    game_turn.state = "AwaitingCardDecision"

    game_session.state_revision += 1

    session.flush()
    return game_turn

def get_ability_reveal(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->AbilityRevealView:
    try:
        game_session, game_player, game_round = (
            game_context.get_locked_game_round_context(
                session,
                user_account,
                game_session_id
            )
        )

        if game_session.state != "Playing":
            raise exceptions.InvalidGameStateException()
        _ensure_gameplay_round(game_round)

        game_turn = _get_active_game_turn(
            session,
            game_session.id,
            game_round.id
        )
        if game_turn is None:
            raise exceptions.GameNotAccessibleException()
        if game_turn.state != "AwaitingRevealConfirmation":
            raise exceptions.GameTurnStateErrorException()

        now = datetime.now(timezone.utc)
        if game_turn.deadline_at <= now:
            raise exceptions.GameTurnTimeoutException()
        if game_turn.game_player_id != game_player.id:
            raise exceptions.RequesterWrongException()

        ability = _get_active_game_turn_ability(session, game_turn.id)
        if (ability is None or
            ability.game_session_id != game_session.id or
            ability.game_round_id != game_round.id or
            ability.ability_type not in ("Peek", "Spy") or
            ability.confirmed_at is None or
            ability.target_card_id is None):
            raise exceptions.InvalidGameStateException()
        if ability.ability_deadline_at <= now:
            raise exceptions.AbilityWindowExpiredException()

        target_row = session.execute(
            select(GameCard, GamePlayer).join(
                GamePlayer,
                GameCard.owner_game_player_id == GamePlayer.id
            ).where(
                GameCard.id == ability.target_card_id,
                GameCard.game_session_id == game_session.id,
                GameCard.game_round_id == game_round.id,
                GameCard.location == "Hand",
                GamePlayer.game_session_id == game_session.id
            )
        ).one_or_none()
        if target_row is None:
            raise exceptions.InvalidGameStateException()
        target_card, target_owner = target_row

        result = AbilityRevealView(
            game_session_id=game_session.id,
            round_number=game_round.round_number,
            turn_id=game_turn.id,
            turn_number=game_turn.turn_number,
            account_id=game_player.account_id,
            ability_type=ability.ability_type,
            target_owner_account_id=target_owner.account_id,
            target_position=target_card.position,
            value=target_card.value,
            reveal_deadline_at=min(
                ability.ability_deadline_at,
                game_turn.deadline_at
            ),
            server_time=now,
            state_revision=game_session.state_revision
        )

        session.commit()
        return result
    except Exception:
        session.rollback()
        raise

def get_decision_context(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
)->DecisionContextView:
    try:
        game_session, game_player, game_round = (
            game_context.get_locked_game_round_context(
                session,
                user_account,
                game_session_id
            )
        )

        if game_session.state != "Playing":
            raise exceptions.InvalidGameStateException()
        _ensure_gameplay_round(game_round)

        game_turn = _get_active_game_turn(
            session,
            game_session.id,
            game_round.id
        )
        if game_turn is None:
            raise exceptions.InvalidGameStateException()

        now = datetime.now(timezone.utc)
        if game_turn.deadline_at <= now:
            raise exceptions.GameTurnTimeoutException()
        if game_turn.game_player_id != game_player.id:
            raise exceptions.RequesterWrongException()

        result = _build_decision_context(
            session,
            game_session,
            game_player,
            game_round
        )

        session.commit()
        return result
    except Exception:
        session.rollback()
        raise

def _build_decision_context(
    session: Session,
    game_session: GameSession,
    game_player: GamePlayer,
    game_round: GameRound,
)->DecisionContextView:
    game_turn = _get_active_game_turn(
        session,
        game_session.id,
        game_round.id
    )
    if game_turn is None:
        raise exceptions.InvalidGameStateException()

    now = datetime.now(timezone.utc)
    if game_turn.deadline_at <= now:
        raise exceptions.GameTurnTimeoutException()

    hand_cards = session.execute(
        select(GameCard).where(
            GameCard.game_session_id == game_session.id,
            GameCard.game_round_id == game_round.id,
            GameCard.owner_game_player_id == game_player.id,
            GameCard.location == "Hand"
        ).order_by(
            GameCard.position
        )
    ).scalars().all()
    if not hand_cards:
        raise exceptions.InvalidGameStateException()

    main_card_view = None
    replace_targets: list[DecisionTargetView] = []
    replace_placement: ReplacePlacementView | None = None
    ability_targets: AbilityTargetContextView | None = None
    ability_reveal: AbilityRevealContextView | None = None

    if game_turn.state == "AwaitingAction":
        legal_actions: list[str] = []

        draw_pile_card_count = session.execute(
            select(func.count()).select_from(GameCard).where(
                GameCard.game_session_id == game_session.id,
                GameCard.game_round_id == game_round.id,
                GameCard.location == "DrawPile"
            )
        ).scalar_one()
        if draw_pile_card_count > 0:
            legal_actions.append("DrawFromDrawPile")

        discard_pile_card_count = session.execute(
            select(func.count()).select_from(GameCard).where(
                GameCard.game_session_id == game_session.id,
                GameCard.game_round_id == game_round.id,
                GameCard.location == "DiscardPile"
            )
        ).scalar_one()
        if discard_pile_card_count > 0:
            legal_actions.append("TakeFromDiscardPile")

        if game_round.state == "Playing":
            legal_actions.append("CallCabo")

        if not legal_actions:
            raise exceptions.InvalidGameStateException()

        decision_type = "ChooseAction"

    elif game_turn.state == "AwaitingCardDecision":
        if (game_turn.main_card_source is None or
            game_turn.main_card_source not in ("DrawPile", "DiscardPile")):
            raise exceptions.InvalidGameStateException()

        main_card = _get_pending_main_card(
            session,
            game_session,
            game_round,
            game_turn
        )

        if game_turn.main_card_source == "DrawPile":
            legal_actions = [
                "DiscardDrawPileCard",
                "SingleCardReplace",
            ]
            if len(hand_cards) >= 2:
                legal_actions.append("MultiCardReplace")

            ability_type = ABILITY_BY_CARD_VALUE.get(main_card.value)
            if ability_type is not None:
                hand_cards_with_players = _get_hand_cards_with_players(
                    session,
                    game_session,
                    game_round
                )
                if _has_legal_ability_target(
                    hand_cards_with_players,
                    game_player.id,
                    ability_type
                ):
                    legal_actions.append(f"Use{ability_type}")

            main_card_view = DrawPileMainCardDecisionView()
        else:
            legal_actions = ["SingleCardReplace"]
            if len(hand_cards) >= 2:
                legal_actions.append("MultiCardReplace")
            main_card_view = DiscardPileMainCardDecisionView(
                value=main_card.value
            )

        replace_targets = [
            DecisionTargetView(
                owner_account_id=game_player.account_id,
                position=game_card.position,
                face_up=game_card.face_up
            )
            for game_card in hand_cards
        ]
        decision_type = "HandleMainCard"

    elif game_turn.state == "AwaitingAbilityTarget":
        ability = _get_active_game_turn_ability(session, game_turn.id)
        if (ability is None or
            ability.game_session_id != game_session.id or
            ability.game_round_id != game_round.id or
            ability.confirmed_at is not None or
            ability.target_card_id is not None):
            raise exceptions.InvalidGameStateException()
        if ability.ability_deadline_at <= now:
            raise exceptions.AbilityWindowExpiredException()

        hand_cards_with_players = _get_hand_cards_with_players(
            session,
            game_session,
            game_round
        )
        (
            peek_candidates,
            spy_candidates,
            swap_own_candidates,
            swap_other_candidates
        ) = _build_ability_target_views(
            hand_cards_with_players,
            game_player.id
        )
        ability_targets = AbilityTargetContextView(
            decision_token=ability.decision_token,
            ability_type=ability.ability_type,
            ability_deadline_at=ability.ability_deadline_at,
            peek_candidates=peek_candidates,
            spy_candidates=spy_candidates,
            swap_own_candidates=swap_own_candidates,
            swap_other_candidates=swap_other_candidates
        )

        if ability.ability_type == "Peek":
            legal_actions = ["ConfirmPeekTarget", "EndAbility"]
            if _can_undo_ability_discard(
                session,
                game_session,
                game_round,
                game_turn,
                ability,
                now
            ):
                legal_actions.append("UndoAbilityDiscard")
        elif ability.ability_type == "Spy":
            legal_actions = ["ConfirmSpyTarget", "EndAbility"]
            if _can_undo_ability_discard(
                session,
                game_session,
                game_round,
                game_turn,
                ability,
                now
            ):
                legal_actions.append("UndoAbilityDiscard")
        elif ability.ability_type == "Swap":
            legal_actions = ["ConfirmSwapTargets", "EndAbility"]
        else:
            raise exceptions.InvalidGameStateException()

        decision_type = "ChooseAbilityTarget"

    elif game_turn.state == "AwaitingRevealConfirmation":
        ability = _get_active_game_turn_ability(session, game_turn.id)
        if (ability is None or
            ability.game_session_id != game_session.id or
            ability.game_round_id != game_round.id or
            ability.ability_type not in ("Peek", "Spy") or
            ability.confirmed_at is None or
            ability.target_card_id is None):
            raise exceptions.InvalidGameStateException()
        if ability.ability_deadline_at <= now:
            raise exceptions.AbilityWindowExpiredException()

        target_row = session.execute(
            select(GameCard, GamePlayer).join(
                GamePlayer,
                GameCard.owner_game_player_id == GamePlayer.id
            ).where(
                GameCard.id == ability.target_card_id,
                GameCard.game_session_id == game_session.id,
                GameCard.game_round_id == game_round.id,
                GameCard.location == "Hand",
                GamePlayer.game_session_id == game_session.id
            )
        ).one_or_none()
        if target_row is None:
            raise exceptions.InvalidGameStateException()
        target_card, target_owner = target_row

        ability_reveal = AbilityRevealContextView(
            decision_token=ability.decision_token,
            ability_type=ability.ability_type,
            target_owner_account_id=target_owner.account_id,
            target_position=target_card.position,
            ability_deadline_at=ability.ability_deadline_at
        )
        legal_actions = ["EndAbility"]
        decision_type = "ObserveAbilityReveal"

    elif game_turn.state == "AwaitingPlacement":
        if (game_turn.main_card_source is None or
            game_turn.main_card_source not in ("DrawPile", "DiscardPile")):
            raise exceptions.InvalidGameStateException()

        main_card = _get_pending_main_card(
            session,
            game_session,
            game_round,
            game_turn
        )
        replace = _get_game_turn_replace(session, game_turn.id)
        if (replace is None or
            replace.game_session_id != game_session.id or
            replace.game_round_id != game_round.id or
            replace.committed_at is not None):
            raise exceptions.InvalidGameStateException()

        selected_cards = _load_selected_replace_cards(
            session,
            game_session,
            game_round,
            game_player,
            replace
        )
        replace_targets = [
            DecisionTargetView(
                owner_account_id=game_player.account_id,
                position=game_card.position,
                face_up=game_card.face_up
            )
            for game_card in selected_cards
        ]

        if game_turn.main_card_source == "DrawPile":
            main_card_view = DrawPileMainCardDecisionView()
        else:
            main_card_view = DiscardPileMainCardDecisionView(
                value=main_card.value
            )

        if replace.outcome == "Success":
            if replace.new_card_position is not None:
                raise exceptions.InvalidGameStateException()

            legal_actions = ["ChooseNewCardPosition"]
            replace_placement = ReplacePlacementView(
                decision_token=replace.decision_token,
                task="ChooseNewCardPosition",
                candidate_positions=[
                    game_card.position
                    for game_card in selected_cards
                ],
            )
        elif replace.outcome == "Mismatch":
            if replace.main_card_side is None:
                legal_actions = ["ChooseMainCardSide"]
                replace_placement = ReplacePlacementView(
                    decision_token=replace.decision_token,
                    task="ChooseMainCardSide",
                )
            elif (len(selected_cards) >= 3 and
                  replace.penalty_card_id is not None and
                  replace.penalty_card_side is None):
                legal_actions = ["ChoosePenaltyCardSide"]
                replace_placement = ReplacePlacementView(
                    decision_token=replace.decision_token,
                    task="ChoosePenaltyCardSide",
                    main_card_side=replace.main_card_side,
                )
            else:
                raise exceptions.InvalidGameStateException()
        else:
            raise exceptions.InvalidGameStateException()

        decision_type = "HandleReplacePlacement"

    else:
        raise exceptions.InvalidGameStateException()

    return DecisionContextView(
        game_session_id=game_session.id,
        round_number=game_round.round_number,
        turn_id=game_turn.id,
        turn_number=game_turn.turn_number,
        account_id=game_player.account_id,
        decision_type=decision_type,
        main_card=main_card_view,
        legal_actions=legal_actions,
        replace_targets=replace_targets,
        replace_placement=replace_placement,
        ability_targets=ability_targets,
        ability_reveal=ability_reveal,
        deadline_at=game_turn.deadline_at,
        server_time=now,
        state_revision=game_session.state_revision,
    )


def expire_game_turn(
    session: Session,
    game_session_id: UUID,
)->GameTurnTimeoutResult:
    try:
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        if (game_session is None or
            game_session.ended_at is not None or
            game_session.state != "Playing"):
            session.commit()
            return GameTurnTimeoutResult(status="NotApplicable")

        game_round = game_context.get_active_round(
            session,
            game_session_id
        )
        if game_round is None or game_round.state not in GAMEPLAY_ROUND_STATES:
            session.commit()
            return GameTurnTimeoutResult(status="NotApplicable")

        game_turn = _get_active_game_turn(
            session,
            game_session.id,
            game_round.id
        )
        if game_turn is None:
            session.commit()
            return GameTurnTimeoutResult(status="NotApplicable")

        now = datetime.now(timezone.utc)
        active_ability: GameTurnAbility | None = None
        due_at = game_turn.deadline_at
        if game_turn.state in (
            "AwaitingAbilityTarget",
            "AwaitingRevealConfirmation"
        ):
            active_ability = _get_active_game_turn_ability(
                session,
                game_turn.id
            )
            if active_ability is None:
                raise RuntimeError(
                    "Ability Turn has no active ability"
                )
            due_at = min(
                due_at,
                active_ability.ability_deadline_at
            )

        if due_at > now:
            session.commit()
            return GameTurnTimeoutResult(status="NotDue")

        if game_turn.state == "AwaitingAction":
            draw_card = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == game_session.id,
                    GameCard.game_round_id == game_round.id,
                    GameCard.location == "DrawPile"
                ).order_by(
                    GameCard.position
                ).limit(1)
            ).scalar_one_or_none()
            if draw_card is None:
                raise RuntimeError(
                    "AwaitingAction Turn has no DrawPile card"
                )

            draw_card.location = "PendingAction"
            game_turn.main_card_id = draw_card.id
            game_turn.main_card_source = "DrawPile"
            game_turn.state = "AwaitingCardDecision"

            _discard_pending_main_card(
                session,
                game_session,
                game_round,
                game_turn,
                draw_card,
                now
            )

        elif game_turn.state == "AwaitingCardDecision":
            if (game_turn.main_card_source is None or
                game_turn.main_card_source not in ("DrawPile", "DiscardPile")):
                raise RuntimeError(
                    "AwaitingCardDecision Turn has invalid main card source"
                )

            main_card = _get_pending_main_card(
                session,
                game_session,
                game_round,
                game_turn
            )

            if game_turn.main_card_source == "DrawPile":
                _discard_pending_main_card(
                    session,
                    game_session,
                    game_round,
                    game_turn,
                    main_card,
                    now
                )
            else:
                leftmost_hand_card = session.execute(
                    select(GameCard).where(
                        GameCard.game_session_id == game_session.id,
                        GameCard.game_round_id == game_round.id,
                        GameCard.owner_game_player_id == game_turn.game_player_id,
                        GameCard.location == "Hand"
                    ).order_by(
                        GameCard.position
                    ).limit(1)
                ).scalar_one_or_none()
                if leftmost_hand_card is None:
                    raise RuntimeError(
                        "DiscardPile Turn has no legal hand card"
                    )

                _replace_hand_card_with_pending_main_card(
                    session,
                    game_session,
                    game_round,
                    game_turn,
                    leftmost_hand_card,
                    main_card,
                    now
                )

        elif game_turn.state in (
            "AwaitingAbilityTarget",
            "AwaitingRevealConfirmation"
        ):
            if active_ability is None:
                raise RuntimeError(
                    "Ability Turn has no active ability"
                )

            active_ability.ended_at = now
            _mark_turn_completed(game_turn, now)

        elif game_turn.state == "AwaitingPlacement":
            game_player = session.get(
                GamePlayer,
                game_turn.game_player_id
            )
            if (game_player is None or
                game_player.game_session_id != game_session.id):
                raise RuntimeError(
                    "AwaitingPlacement Turn has no valid GamePlayer"
                )

            replace = _get_game_turn_replace(session, game_turn.id)
            if (replace is None or
                replace.game_session_id != game_session.id or
                replace.game_round_id != game_round.id or
                replace.committed_at is not None):
                raise RuntimeError(
                    "AwaitingPlacement Turn has no open Replace"
                )

            selected_cards = _load_selected_replace_cards(
                session,
                game_session,
                game_round,
                game_player,
                replace
            )
            main_card = _get_pending_main_card(
                session,
                game_session,
                game_round,
                game_turn
            )

            if replace.outcome == "Success":
                if replace.new_card_position is None:
                    replace.new_card_position = selected_cards[0].position

                _commit_multi_replace_success(
                    session,
                    game_session,
                    game_round,
                    game_player,
                    game_turn,
                    replace,
                    selected_cards,
                    main_card,
                    now
                )
            elif replace.outcome == "Mismatch":
                if replace.main_card_side is None:
                    replace.main_card_side = "Left"

                if len(selected_cards) >= 3:
                    if replace.penalty_card_id is None:
                        raise RuntimeError(
                            "Mismatched replacement has no penalty card"
                        )
                    if replace.penalty_card_side is None:
                        replace.penalty_card_side = "Left"

                _commit_multi_replace_mismatch(
                    session,
                    game_session,
                    game_round,
                    game_player,
                    game_turn,
                    replace,
                    selected_cards,
                    main_card,
                    now
                )
            else:
                raise RuntimeError(
                    "AwaitingPlacement Turn has invalid Replace outcome"
                )

        else:
            session.commit()
            return GameTurnTimeoutResult(status="NotApplicable")

        game_session.state_revision += 1

        advance_turn_after_completion(
            session,
            game_session,
            game_round,
            game_turn
        )

        session.commit()
        return GameTurnTimeoutResult(status="Transitioned")
    except Exception:
        session.rollback()
        raise
