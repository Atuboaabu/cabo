from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import create_engine, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (GameCard, GameCommandRequest, GamePlayer, GameRound,
                        GameRoundResult, GameSession, GameTurn, Room,
                        RoomMember, UserAccount)
from app.services import game
from app.worker import game_timeout_worker


engine = create_engine(
    url=settings.test_database_url,
    echo=settings.sql_echo,
)


@dataclass(frozen=True)
class StartedGameFixture:
    game_session_id: uuid.UUID
    game_round_id: uuid.UUID
    room_id: uuid.UUID
    account_ids: list[uuid.UUID]
    player_ids_by_seat: dict[int, uuid.UUID]


def _cleanup(
    game_session_id: uuid.UUID | None,
    room_id: uuid.UUID | None,
    account_ids: list[uuid.UUID],
) -> None:
    with Session(engine) as session:
        if game_session_id is not None:
            session.execute(
                update(GamePlayer).where(
                    GamePlayer.game_session_id == game_session_id
                ).values(
                    initial_peek_1st_card_id=None,
                    initial_peek_2nd_card_id=None,
                )
            )
            session.execute(
                delete(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == game_session_id
                )
            )
            session.execute(
                delete(GameRoundResult).where(
                    GameRoundResult.game_session_id == game_session_id
                )
            )
            session.execute(
                delete(GameTurn).where(
                    GameTurn.game_session_id == game_session_id
                )
            )
            session.execute(
                delete(GameCard).where(
                    GameCard.game_session_id == game_session_id
                )
            )
            session.execute(
                delete(GameRound).where(
                    GameRound.game_session_id == game_session_id
                )
            )
            session.execute(
                delete(GamePlayer).where(
                    GamePlayer.game_session_id == game_session_id
                )
            )
            session.execute(
                delete(GameSession).where(
                    GameSession.id == game_session_id
                )
            )
        if room_id is not None:
            session.execute(
                delete(RoomMember).where(
                    RoomMember.room_id == room_id
                )
            )
            session.execute(
                delete(Room).where(
                    Room.id == room_id
                )
            )
        if account_ids:
            session.execute(
                delete(UserAccount).where(
                    UserAccount.id.in_(account_ids)
                )
            )
        session.commit()


@contextmanager
def started_game(seats: tuple[int, ...] = (0, 1)):
    suffix = uuid.uuid4().hex
    account_ids: list[uuid.UUID] = []
    room_id: uuid.UUID | None = None
    game_session_id: uuid.UUID | None = None
    fixture: StartedGameFixture | None = None

    try:
        with Session(engine) as session:
            users = [
                UserAccount(
                    username=f"r{seat}_{suffix[:8]}",
                    normalized_username=f"r{seat}_{suffix}",
                    email=f"r{seat}_{suffix}@test.local",
                    normalized_email=f"r{seat}_{suffix}@test.local",
                    hashed_password="test-only",
                )
                for seat in seats
            ]
            session.add_all(users)
            session.flush()
            account_ids = [user.id for user in users]

            room = Room(
                room_code=f"R{suffix[:7]}",
                host_account_id=users[0].id,
                state="Lobby",
            )
            session.add(room)
            session.flush()
            room_id = room.id

            now = datetime.now(timezone.utc)
            session.add_all([
                RoomMember(
                    room_id=room.id,
                    account_id=user.id,
                    seat_index=seat,
                    is_ready=(seat != 0),
                    joined_at=now,
                )
                for user, seat in zip(users, seats)
            ])
            session.flush()

            game_session = game.start_game(
                session,
                users[0],
                room.id,
            )
            game_session_id = game_session.id

            game_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == game_session.id
                )
            ).scalar_one()
            players = session.execute(
                select(GamePlayer).where(
                    GamePlayer.game_session_id == game_session.id
                )
            ).scalars().all()

            fixture = StartedGameFixture(
                game_session_id=game_session.id,
                game_round_id=game_round.id,
                room_id=room.id,
                account_ids=account_ids,
                player_ids_by_seat={
                    player.seat_index: player.id
                    for player in players
                },
            )

        yield fixture
    finally:
        _cleanup(game_session_id, room_id, account_ids)


def _get_round(session: Session, fixture: StartedGameFixture) -> GameRound:
    game_round = session.get(GameRound, fixture.game_round_id)
    assert game_round is not None
    return game_round


def test_start_game_creates_initial_reveal_round():
    with started_game() as fixture:
        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"
            assert game_session.state_revision == 0

            game_round = _get_round(session, fixture)
            assert game_round.round_number == 1
            assert game_round.state == "InitialReveal"
            assert game_round.starting_game_player_id is None
            assert game_round.initial_peek_deadline_at is not None
            assert game_round.ended_at is None

            unassigned_card_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id != fixture.game_round_id,
                )
            ).scalar_one()
            assert unassigned_card_count == 0

            viewer = session.get(
                UserAccount,
                fixture.account_ids[0],
            )
            assert viewer is not None
            view = game.get_game_view(
                session,
                viewer,
                fixture.game_session_id,
            )
            assert view.phase == "InitialPeek"
            assert view.active_turn is None
            assert (
                view.initial_peek_deadline_at
                == game_round.initial_peek_deadline_at
            )

            for player in view.players:
                for card in player.hand_cards:
                    assert card.face_up is False
                    assert "value" not in card.model_dump()


def test_initial_peek_completion_transitions_round_and_creates_turn():
    with started_game(seats=(0, 1, 2)) as fixture:
        with Session(engine) as session:
            for index, account_id in enumerate(fixture.account_ids):
                viewer = session.get(UserAccount, account_id)
                assert viewer is not None

                first_peek = game.apply_initial_peek(
                    session,
                    viewer,
                    fixture.game_session_id,
                    0,
                )
                assert first_peek.remaining_peek_count == 1
                second_peek = game.apply_initial_peek(
                    session,
                    viewer,
                    fixture.game_session_id,
                    1,
                )
                assert second_peek.remaining_peek_count == 0

                complete = game.apply_complete_initial_peek(
                    session,
                    viewer,
                    fixture.game_session_id,
                )
                assert complete.all_players_completed is (
                    index == len(fixture.account_ids) - 1
                )

            session.commit()

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 9

            game_round = _get_round(session, fixture)
            assert game_round.state == "Playing"
            assert game_round.starting_game_player_id is not None

            active_turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalars().all()
            assert len(active_turns) == 1
            active_turn = active_turns[0]
            assert active_turn.game_round_id == fixture.game_round_id
            assert active_turn.turn_number == 1
            assert active_turn.state == "AwaitingAction"
            assert (
                active_turn.game_player_id
                == game_round.starting_game_player_id
            )

            viewer = session.get(
                UserAccount,
                fixture.account_ids[0],
            )
            assert viewer is not None
            view = game.get_game_view(
                session,
                viewer,
                fixture.game_session_id,
            )
            assert view.phase == "PlayerTurn"
            assert view.active_turn is not None
            assert view.active_turn.id == active_turn.id
            assert view.initial_peek_deadline_at is None
            assert all(
                player.initial_peek_completed
                for player in view.players
            )
            assert all(
                player.initial_peek_confirmed_positions == []
                for player in view.players
            )
            for player in view.players:
                for card in player.hand_cards:
                    assert "value" not in card.model_dump()


def test_initial_peek_timeout_uses_round_deadline():
    with started_game() as fixture:
        with Session(engine) as session:
            game_round = _get_round(session, fixture)
            game_round.initial_peek_deadline_at = (
                datetime.now(timezone.utc) - timedelta(seconds=1)
            )
            session.commit()

        with Session(engine) as session:
            expired_ids = game_timeout_worker.find_expired_initial_game_ids(
                session,
                10,
                [],
            )
            assert fixture.game_session_id in expired_ids

        with Session(engine) as session:
            result = game.expire_initial_peek(
                session,
                fixture.game_session_id,
            )
            assert result.status == "Transitioned"

        with Session(engine) as session:
            game_round = _get_round(session, fixture)
            assert game_round.state == "Playing"

            players = session.execute(
                select(GamePlayer).where(
                    GamePlayer.game_session_id == fixture.game_session_id
                )
            ).scalars().all()
            assert all(
                player.initial_peek_completed
                for player in players
            )

            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn.game_round_id == fixture.game_round_id
            assert active_turn.turn_number == 1

            expired_ids = game_timeout_worker.find_expired_initial_game_ids(
                session,
                10,
                [],
            )
            assert fixture.game_session_id not in expired_ids


def test_only_one_active_round_is_allowed_per_game():
    with started_game() as fixture:
        now = datetime.now(timezone.utc)
        with Session(engine) as session:
            session.add(
                GameRound(
                    game_session_id=fixture.game_session_id,
                    round_number=2,
                    state="Playing",
                    starting_game_player_id=(
                        fixture.player_ids_by_seat[0]
                    ),
                    started_at=now,
                )
            )
            with pytest.raises(IntegrityError):
                session.flush()
            session.rollback()

        with Session(engine) as session:
            active_round_count = session.execute(
                select(func.count()).select_from(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.state.in_(
                        ("InitialReveal", "Playing", "FinalTurns", "Settling")
                    ),
                )
            ).scalar_one()
            assert active_round_count == 1

        with Session(engine) as session:
            session.add(
                GameRound(
                    game_session_id=fixture.game_session_id,
                    round_number=2,
                    state="Completed",
                    starting_game_player_id=(
                        fixture.player_ids_by_seat[0]
                    ),
                    started_at=now,
                    ended_at=now,
                )
            )
            session.commit()

        with Session(engine) as session:
            round_count = session.execute(
                select(func.count()).select_from(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert round_count == 2


def test_game_view_ignores_cards_from_other_rounds():
    with started_game() as fixture:
        with Session(engine) as session:
            viewer = session.get(
                UserAccount,
                fixture.account_ids[0],
            )
            assert viewer is not None
            before = game.get_game_view(
                session,
                viewer,
                fixture.game_session_id,
            )

        now = datetime.now(timezone.utc)
        with Session(engine) as session:
            historical_round = GameRound(
                game_session_id=fixture.game_session_id,
                round_number=2,
                state="Completed",
                starting_game_player_id=fixture.player_ids_by_seat[0],
                started_at=now,
                ended_at=now,
            )
            session.add(historical_round)
            session.flush()
            session.add_all([
                GameCard(
                    game_session_id=fixture.game_session_id,
                    game_round_id=historical_round.id,
                    value=13,
                    location="DrawPile",
                    owner_game_player_id=None,
                    position=0,
                ),
                GameCard(
                    game_session_id=fixture.game_session_id,
                    game_round_id=historical_round.id,
                    value=12,
                    location="DiscardPile",
                    owner_game_player_id=None,
                    position=0,
                    face_up=True,
                ),
            ])
            session.commit()

        with Session(engine) as session:
            viewer = session.get(
                UserAccount,
                fixture.account_ids[0],
            )
            assert viewer is not None
            after = game.get_game_view(
                session,
                viewer,
                fixture.game_session_id,
            )
            assert after.draw_pile.card_count == before.draw_pile.card_count
            assert (
                after.discard_pile.top_card_value
                == before.discard_pile.top_card_value
            )