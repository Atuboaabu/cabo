from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.exc import exceptions
from app.models import (GameCard, GameCommandRequest, GamePlayer, GameRound,
                        GameRoundResult, GameSession, GameTurn, GameTurnAbility,
                        GameTurnReplace, Room, RoomMember, UserAccount)
from app.services import game, game_command
from app.services import room as room_service


engine = create_engine(
    url=settings.test_database_url,
    echo=settings.sql_echo,
)


@dataclass(frozen=True)
class LifecycleFixture:
    room_id: uuid.UUID
    account_by_seat: dict[int, uuid.UUID]
    game_session_id: uuid.UUID | None
    game_round_id: uuid.UUID | None
    game_turn_id: uuid.UUID | None


def _cleanup(
    game_session_id: uuid.UUID | None,
    room_id: uuid.UUID | None,
    account_ids: list[uuid.UUID],
) -> None:
    with Session(engine) as session:
        if game_session_id is not None:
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
                delete(GameTurnReplace).where(
                    GameTurnReplace.game_session_id == game_session_id
                )
            )
            session.execute(
                delete(GameTurnAbility).where(
                    GameTurnAbility.game_session_id == game_session_id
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
                delete(Room).where(Room.id == room_id)
            )
        if account_ids:
            session.execute(
                delete(UserAccount).where(
                    UserAccount.id.in_(account_ids)
                )
            )
        session.commit()


@contextmanager
def room_fixture(
    *,
    room_state: str,
    seats: tuple[int, ...] = (0, 1, 2),
    with_game: bool | None = None,
    ready_by_seat: dict[int, bool] | None = None,
    joined_offsets_by_seat: dict[int, int] | None = None,
):
    with_game = (room_state == "Playing") if with_game is None else with_game
    suffix = uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    account_ids: list[uuid.UUID] = []
    room_id: uuid.UUID | None = None
    game_session_id: uuid.UUID | None = None
    game_round_id: uuid.UUID | None = None
    game_turn_id: uuid.UUID | None = None
    fixture: LifecycleFixture | None = None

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
            account_by_seat = {
                seat: user.id
                for user, seat in zip(users, seats)
            }

            room = Room(
                room_code=f"L{suffix[:7]}",
                host_account_id=users[0].id,
                state=room_state,
            )
            session.add(room)
            session.flush()
            room_id = room.id

            session.add_all([
                RoomMember(
                    room_id=room.id,
                    account_id=user.id,
                    seat_index=seat,
                    is_ready=(ready_by_seat or {}).get(seat, False),
                    joined_at=(
                        now - timedelta(
                            minutes=(joined_offsets_by_seat or {}).get(seat, 0)
                        )
                    ),
                )
                for user, seat in zip(users, seats)
            ])
            session.flush()

            if with_game:
                game_session = GameSession(
                    room_id=room.id,
                    state="Playing",
                    state_revision=5,
                )
                session.add(game_session)
                session.flush()
                game_session_id = game_session.id

                players = [
                    GamePlayer(
                        game_session_id=game_session.id,
                        account_id=user.id,
                        seat_index=seat,
                        initial_peek_completed=True,
                    )
                    for user, seat in zip(users, seats)
                ]
                session.add_all(players)
                session.flush()

                game_round = GameRound(
                    game_session_id=game_session.id,
                    round_number=1,
                    state="Playing",
                    starting_game_player_id=players[0].id,
                    started_at=now,
                    ended_at=None,
                )
                session.add(game_round)
                session.flush()
                game_round_id = game_round.id

                hand_cards: list[GameCard] = []
                for player in players:
                    for position in range(4):
                        hand_card = GameCard(
                            game_session_id=game_session.id,
                            game_round_id=game_round.id,
                            value=(player.seat_index + position) % 14,
                            location="Hand",
                            owner_game_player_id=player.id,
                            position=position,
                            face_up=False,
                        )
                        session.add(hand_card)
                        hand_cards.append(hand_card)
                for position in range(5):
                    session.add(
                        GameCard(
                            game_session_id=game_session.id,
                            game_round_id=game_round.id,
                            value=4,
                            location="DrawPile",
                            owner_game_player_id=None,
                            position=position,
                            face_up=False,
                        )
                    )
                session.add(
                    GameCard(
                        game_session_id=game_session.id,
                        game_round_id=game_round.id,
                        value=3,
                        location="DiscardPile",
                        owner_game_player_id=None,
                        position=0,
                        face_up=True,
                    )
                )
                session.flush()

                game_turn = GameTurn(
                    game_session_id=game_session.id,
                    game_round_id=game_round.id,
                    game_player_id=players[0].id,
                    turn_number=1,
                    state="AwaitingAction",
                    started_at=now,
                    deadline_at=now + timedelta(seconds=90),
                )
                session.add(game_turn)
                session.flush()
                game_turn_id = game_turn.id

                session.add(
                    GameTurnAbility(
                        game_turn_id=game_turn.id,
                        game_session_id=game_session.id,
                        game_round_id=game_round.id,
                        sequence=1,
                        ability_type="Peek",
                        source_card_id=hand_cards[0].id,
                        ability_deadline_at=now + timedelta(seconds=15),
                        ended_at=None,
                    )
                )

            session.commit()

            fixture = LifecycleFixture(
                room_id=room.id,
                account_by_seat=account_by_seat,
                game_session_id=game_session_id,
                game_round_id=game_round_id,
                game_turn_id=game_turn_id,
            )

        yield fixture
    finally:
        _cleanup(game_session_id, room_id, account_ids)


def _get_user(session: Session, fixture: LifecycleFixture, seat: int) -> UserAccount:
    user = session.get(UserAccount, fixture.account_by_seat[seat])
    assert user is not None
    return user


def _members_by_seat(
    session: Session,
    room_id: uuid.UUID,
) -> dict[int, RoomMember]:
    return {
        member.seat_index: member
        for member in session.execute(
            select(RoomMember).where(
                RoomMember.room_id == room_id
            )
        ).scalars().all()
    }


def test_playing_kick_aborts_game_and_returns_room_to_lobby():
    with room_fixture(
        room_state="Playing",
        seats=(0, 1, 2),
        ready_by_seat={1: True, 2: True},
    ) as fixture:
        with Session(engine) as session:
            host = _get_user(session, fixture, 0)
            aborted_game_session_id = room_service.kick_room_member(
                session,
                host,
                fixture.room_id,
                fixture.account_by_seat[2],
            )
        assert aborted_game_session_id == fixture.game_session_id

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.state == "Lobby"

            game_session = session.get(GameSession, fixture.game_session_id)
            assert game_session is not None
            assert game_session.state == "Aborted"
            assert game_session.ended_at is not None
            assert game_session.state_revision == 6

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Aborted"
            assert game_round.ended_at is not None

            game_turn = session.get(GameTurn, fixture.game_turn_id)
            assert game_turn is not None
            assert game_turn.state == "Aborted"
            assert game_turn.ended_at is not None

            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_turn_id == fixture.game_turn_id
                )
            ).scalar_one()
            assert ability.ended_at is not None

            members = _members_by_seat(session, fixture.room_id)
            assert members[0].left_at is None
            assert members[1].left_at is None
            assert members[2].left_at is not None
            assert members[0].is_ready is False
            assert members[1].is_ready is False

            result_rows = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id
                )
            ).scalars().all()
            assert result_rows == []

            host = session.get(UserAccount, fixture.account_by_seat[0])
            assert host is not None
            aborted_result = game.get_game_result(
                session,
                host,
                fixture.game_session_id,
            )
            assert aborted_result.state == "Aborted"
            assert aborted_result.winner_account_ids == []
            assert aborted_result.active_round_number is None
            assert aborted_result.latest_completed_round is None

            with pytest.raises(exceptions.GameMembersNotReadyException):
                game.validate_start_game(session, host, fixture.room_id)

            member = members[1]
            member.is_ready = True
            session.commit()

        with Session(engine) as session:
            host = session.get(UserAccount, fixture.account_by_seat[0])
            assert host is not None
            restarted_room, restarted_members = game.validate_start_game(
                session,
                host,
                fixture.room_id,
            )
            assert restarted_room.state == "Lobby"
            assert len(restarted_members) == 2


def test_playing_disband_aborts_game_and_closes_room():
    with room_fixture(
        room_state="Playing",
        seats=(0, 1, 2),
        ready_by_seat={1: True},
    ) as fixture:
        with Session(engine) as session:
            host = _get_user(session, fixture, 0)
            aborted_game_session_id = room_service.disband_room(
                session,
                host,
                fixture.room_id,
            )
        assert aborted_game_session_id == fixture.game_session_id

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.state == "Closed"

            game_session = session.get(GameSession, fixture.game_session_id)
            assert game_session is not None
            assert game_session.state == "Aborted"
            assert game_session.ended_at is not None

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Aborted"

            game_turn = session.get(GameTurn, fixture.game_turn_id)
            assert game_turn is not None
            assert game_turn.state == "Aborted"

            members = _members_by_seat(session, fixture.room_id)
            assert all(
                member.left_at is not None
                for member in members.values()
            )


def test_playing_leave_is_rejected_for_host_and_member():
    with room_fixture(
        room_state="Playing",
        seats=(0, 1),
    ) as fixture:
        for seat in (0, 1):
            with Session(engine) as session:
                user = _get_user(session, fixture, seat)
                with pytest.raises(exceptions.RoomStateNotLobbyException):
                    room_service.leave_room(
                        session,
                        user,
                        fixture.room_id,
                    )


def test_playing_kick_without_active_game_is_rejected():
    with room_fixture(
        room_state="Playing",
        seats=(0, 1, 2),
        with_game=False,
    ) as fixture:
        with Session(engine) as session:
            host = _get_user(session, fixture, 0)
            with pytest.raises(exceptions.InvalidGameStateException):
                room_service.kick_room_member(
                    session,
                    host,
                    fixture.room_id,
                    fixture.account_by_seat[2],
                )

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.state == "Playing"

            members = _members_by_seat(session, fixture.room_id)
            assert all(
                member.left_at is None
                for member in members.values()
            )


def test_lobby_kick_preserves_other_members_ready():
    with room_fixture(
        room_state="Lobby",
        seats=(0, 1, 2),
        ready_by_seat={1: True, 2: True},
    ) as fixture:
        with Session(engine) as session:
            host = _get_user(session, fixture, 0)
            game_session_id = room_service.kick_room_member(
                session,
                host,
                fixture.room_id,
                fixture.account_by_seat[2],
            )
        assert game_session_id is None

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.state == "Lobby"

            members = _members_by_seat(session, fixture.room_id)
            assert members[2].left_at is not None
            assert members[1].left_at is None
            assert members[1].is_ready is True


def test_lobby_host_leave_transfers_host_to_earliest_member():
    with room_fixture(
        room_state="Lobby",
        seats=(0, 1, 2),
        ready_by_seat={1: True, 2: True},
        joined_offsets_by_seat={0: 10, 1: 5, 2: 1},
    ) as fixture:
        with Session(engine) as session:
            host = _get_user(session, fixture, 0)
            room_closed = room_service.leave_room(
                session,
                host,
                fixture.room_id,
            )
        assert room_closed is False

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.state == "Lobby"
            assert room.host_account_id == fixture.account_by_seat[1]

            members = _members_by_seat(session, fixture.room_id)
            assert members[0].left_at is not None
            assert members[1].left_at is None
            assert members[2].left_at is None
            assert members[1].is_ready is True
            assert members[2].is_ready is True


def test_lobby_last_member_leave_closes_room():
    with room_fixture(
        room_state="Lobby",
        seats=(0,),
    ) as fixture:
        with Session(engine) as session:
            host = _get_user(session, fixture, 0)
            room_closed = room_service.leave_room(
                session,
                host,
                fixture.room_id,
            )
        assert room_closed is True

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.state == "Closed"

            members = _members_by_seat(session, fixture.room_id)
            assert members[0].left_at is not None


def test_aborted_game_rejects_subsequent_commands():
    with room_fixture(
        room_state="Playing",
        seats=(0, 1),
    ) as fixture:
        with Session(engine) as session:
            host = _get_user(session, fixture, 0)
            room_service.kick_room_member(
                session,
                host,
                fixture.room_id,
                fixture.account_by_seat[1],
            )

        with Session(engine) as session:
            host = session.get(UserAccount, fixture.account_by_seat[0])
            assert host is not None
            outcome = game_command.draw_from_drawpile_command(
                session,
                host,
                fixture.game_session_id,
                uuid.uuid4(),
            )
        assert outcome.status == "Rejected"
        assert outcome.reason == "GAME_ENDED"
