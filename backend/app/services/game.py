from uuid import UUID
from sqlalchemy.orm import Session
from sqlalchemy import select, exists, update, func
from datetime import datetime, timezone, timedelta
import random
from collections import defaultdict

from app.models import (UserAccount, Room, RoomMember,
                        GameSession, GamePlayer, GameRound, GameCard,
                        GameTurn)
from app.exc import exceptions
from app.schemas import (GameStartResponse, InitialPeekResult,
                         InitialPeekCompleteResult, InitialPeekTimeoutResult,
                         GamePlayerView, GameView, FaceDownCardView, FaceUpCardView,
                         CardView, DrawPileView, DiscardPileView, DrawPilePrivateView, 
                         ActiveTurnView, InitialPeekCardView,
                         InitialPeekPrivateView, TakeFromDiscardPileResult,
                         DecisionContextView, DecisionTargetView,
                         DrawPileMainCardDecisionView,
                         DiscardPileMainCardDecisionView,
                         GameTurnTimeoutResult)
from app.database import engine
from app.services import auth, game_context
from app.services.game_turn import advance_turn_after_completion
from app.game_logic import (build_cabo_deck, shuffle_deck, deal_initial_cards,
                            INITIAL_PEEK_DURATION_SECONDS, TURN_DURATION_SECONDS)
from app.database import engine

ROUND_STATE_TO_LEGACY_PHASE = {
    "InitialReveal": "InitialPeek",
    "Playing": "PlayerTurn",
    "Settling": "Settling",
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
        elif game_round.state == "Playing":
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
        elif game_round.state == "Settling":
            if game_turn is not None:
                raise exceptions.InvalidGameStateException()
        else:
            raise exceptions.InvalidGameStateException()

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
            initial_peek_deadline_at=(
                game_round.initial_peek_deadline_at
                if game_round.state == "InitialReveal"
                else None
            ),
            server_time=datetime.now(timezone.utc),
            schema_version=1,
            state_revision=game_session.state_revision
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
        except exceptions.InvalidCookieException:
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

    if (game_session.state != "Playing" or 
        game_round.state != "Playing"):
        raise exceptions.InvalidGameStateException()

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

        if (game_session.state != "Playing" or 
            game_round.state != "Playing"):
            raise exceptions.InvalidGameStateException()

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

    if (game_session.state != "Playing" or 
        game_round.state != "Playing"):
        raise exceptions.InvalidGameStateException()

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

    if (game_session.state != "Playing" or 
        game_round.state != "Playing"):
        raise exceptions.InvalidGameStateException()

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

    if (game_session.state != "Playing" or
        game_round.state != "Playing"):
        raise exceptions.InvalidGameStateException()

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

        if (game_session.state != "Playing" or
            game_round.state != "Playing"):
            raise exceptions.InvalidGameStateException()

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
                main_card_view = DrawPileMainCardDecisionView()
            else:
                legal_actions = ["SingleCardReplace"]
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

        else:
            raise exceptions.InvalidGameStateException()

        result = DecisionContextView(
            game_session_id=game_session.id,
            round_number=game_round.round_number,
            turn_id=game_turn.id,
            turn_number=game_turn.turn_number,
            account_id=game_player.account_id,
            decision_type=decision_type,
            main_card=main_card_view,
            legal_actions=legal_actions,
            replace_targets=replace_targets,
            deadline_at=game_turn.deadline_at,
            server_time=now,
            state_revision=game_session.state_revision,
        )

        session.commit()
        return result
    except Exception:
        session.rollback()
        raise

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
        if game_round is None or game_round.state != "Playing":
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
        if game_turn.deadline_at > now:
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
