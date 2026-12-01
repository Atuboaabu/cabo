from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import threading
import uuid

import pytest
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.exc import exceptions
from app.models import (GameCard, GameCommandRequest, GamePlayer, GameRound,
                        GameRoundResult, GameSession, GameTurn, GameTurnAbility,
                        GameTurnReplace, Room, RoomMember, UserAccount)
from app.services import game, game_command, game_turn
from app.services import room as room_service
from app.worker import game_timeout_worker


engine = create_engine(
    url=settings.test_database_url,
    echo=settings.sql_echo,
)


@dataclass(frozen=True)
class GameFixture:
    game_session_id: uuid.UUID
    game_round_id: uuid.UUID
    account_by_seat: dict[int, uuid.UUID]
    player_by_seat: dict[int, uuid.UUID]
    acting_seat: int
    main_card_id: uuid.UUID | None
    old_card_id: uuid.UUID
    old_card_value: int
    main_card_source: str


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
def game_fixture(
    *,
    seats: tuple[int, ...] = (0, 1),
    acting_seat: int = 0,
    draw_pile_count: int = 10,
    main_card_source: str = "DrawPile",
    main_card_value: int = 11,
    turn_state: str = "AwaitingCardDecision",
    deadline_offset: timedelta = timedelta(seconds=90),
    acting_hand_values: tuple[int, ...] | None = None,
    hand_values_by_seat: dict[int, tuple[int, ...]] | None = None,
):
    suffix = uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    account_ids: list[uuid.UUID] = []
    room_id: uuid.UUID | None = None
    game_session_id: uuid.UUID | None = None
    fixture: GameFixture | None = None

    try:
        with Session(engine) as session:
            users = [
                UserAccount(
                    username=f"u{seat}_{suffix[:8]}",
                    normalized_username=f"u{seat}_{suffix}",
                    email=f"u{seat}_{suffix}@test.local",
                    normalized_email=f"u{seat}_{suffix}@test.local",
                    hashed_password="test-only",
                )
                for seat in seats
            ]
            session.add_all(users)
            session.flush()
            account_ids = [user.id for user in users]

            room = Room(
                room_code=f"T{suffix[:7]}",
                host_account_id=users[0].id,
                state="Playing",
            )
            session.add(room)
            session.flush()
            room_id = room.id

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
            player_by_seat = {
                player.seat_index: player.id
                for player in players
            }
            account_by_seat = {
                seat: user.id
                for user, seat in zip(users, seats)
            }
            acting_player = next(
                player
                for player in players
                if player.seat_index == acting_seat
            )

            game_round = GameRound(
                game_session_id=game_session.id,
                round_number=1,
                state="Playing",
                starting_game_player_id=acting_player.id,
                initial_peek_deadline_at=None,
                started_at=now,
                ended_at=None,
            )
            session.add(game_round)
            session.flush()

            old_card: GameCard | None = None
            for player in players:
                for position in range(4):
                    game_card = GameCard(
                        game_session_id=game_session.id,
                        game_round_id=game_round.id,
                        value=(
                            hand_values_by_seat[player.seat_index][position]
                            if (
                                hand_values_by_seat is not None and
                                player.seat_index in hand_values_by_seat
                            )
                            else (
                                acting_hand_values[position]
                                if (
                                    player.seat_index == acting_seat and
                                    acting_hand_values is not None
                                )
                                else (
                                    7
                                    if player.seat_index == acting_seat and position == 0
                                    else (player.seat_index + position) % 14
                                )
                            )
                        ),
                        location="Hand",
                        owner_game_player_id=player.id,
                        position=position,
                        face_up=False,
                    )
                    session.add(game_card)
                    if player.seat_index == acting_seat and position == 0:
                        old_card = game_card

            main_card: GameCard | None = None
            if turn_state == "AwaitingCardDecision":
                main_card = GameCard(
                    game_session_id=game_session.id,
                    game_round_id=game_round.id,
                    value=main_card_value,
                    location="PendingAction",
                    owner_game_player_id=None,
                    position=0,
                    face_up=(main_card_source == "DiscardPile"),
                )
                session.add(main_card)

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

            for position in range(draw_pile_count):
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

            session.flush()
            assert old_card is not None

            session.add(
                GameTurn(
                    game_session_id=game_session.id,
                    game_round_id=game_round.id,
                    game_player_id=acting_player.id,
                    turn_number=1,
                    state=turn_state,
                    started_at=(
                        now + deadline_offset - timedelta(seconds=90)
                    ),
                    deadline_at=now + deadline_offset,
                    main_card_id=main_card.id if main_card else None,
                    main_card_source=(
                        main_card_source if main_card else None
                    ),
                )
            )
            session.commit()

            fixture = GameFixture(
                game_session_id=game_session.id,
                game_round_id=game_round.id,
                account_by_seat=account_by_seat,
                player_by_seat=player_by_seat,
                acting_seat=acting_seat,
                main_card_id=main_card.id if main_card else None,
                old_card_id=old_card.id,
                old_card_value=old_card.value,
                main_card_source=main_card_source,
            )

        yield fixture
    finally:
        _cleanup(game_session_id, room_id, account_ids)


def replace(fixture: GameFixture, request_id: uuid.UUID, position: int = 0):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[fixture.acting_seat],
        )
        assert user is not None
        return game_command.single_card_replace_command(
            session,
            user,
            fixture.game_session_id,
            request_id,
            position,
        )


def discard(
    fixture: GameFixture,
    request_id: uuid.UUID,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game_command.discard_draw_pile_card_command(
            session,
            user,
            fixture.game_session_id,
            request_id,
        )


def get_decision_context(fixture: GameFixture, seat: int | None = None):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game.get_decision_context(
            session,
            user,
            fixture.game_session_id,
        )


def draw_from_drawpile(
    fixture: GameFixture,
    request_id: uuid.UUID,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game_command.draw_from_drawpile_command(
            session,
            user,
            fixture.game_session_id,
            request_id,
        )


def expire(fixture: GameFixture):
    with Session(engine) as session:
        return game.expire_game_turn(
            session,
            fixture.game_session_id,
        )


def start_next_round(fixture: GameFixture):
    with Session(engine) as session:
        game_round = session.execute(
            select(GameRound).where(
                GameRound.game_session_id == fixture.game_session_id,
                GameRound.state == "RoundIntermission",
            )
        ).scalar_one()
        game_round.ready_deadline_at = (
            datetime.now(timezone.utc) - timedelta(seconds=1)
        )
        session.commit()

    with Session(engine) as session:
        return game.expire_round_intermission(
            session,
            fixture.game_session_id,
        )


def call_cabo(
    fixture: GameFixture,
    request_id: uuid.UUID,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game_command.call_cabo_command(
            session,
            user,
            fixture.game_session_id,
            request_id,
        )


def get_game_result(
    fixture: GameFixture,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game.get_game_result(
            session,
            user,
            fixture.game_session_id,
        )


def multi_replace(
    fixture: GameFixture,
    request_id: uuid.UUID,
    positions: list[int],
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[fixture.acting_seat],
        )
        assert user is not None
        return game_command.multi_card_replace_command(
            session,
            user,
            fixture.game_session_id,
            request_id,
            positions,
        )


def complete_placement(
    fixture: GameFixture,
    request_id: uuid.UUID,
    decision_token: uuid.UUID,
    choice: dict,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game_command.complete_replace_placement_command(
            session,
            user,
            fixture.game_session_id,
            request_id,
            decision_token,
            choice,
        )


def discard_with_ability(
    fixture: GameFixture,
    request_id: uuid.UUID,
    ability: str,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game_command.discard_draw_pile_card_with_ability_command(
            session,
            fixture.game_session_id,
            user,
            request_id,
            ability,
        )


def confirm_ability_target(
    fixture: GameFixture,
    request_id: uuid.UUID,
    decision_token: uuid.UUID,
    target: dict,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game_command.confirm_ability_target_command(
            session,
            fixture.game_session_id,
            user,
            request_id,
            decision_token,
            target,
        )


def end_ability(
    fixture: GameFixture,
    request_id: uuid.UUID,
    decision_token: uuid.UUID,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game_command.end_ability_command(
            session,
            fixture.game_session_id,
            user,
            request_id,
            decision_token,
        )


def undo_ability_discard(
    fixture: GameFixture,
    request_id: uuid.UUID,
    decision_token: uuid.UUID,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game_command.undo_ability_discard_command(
            session,
            fixture.game_session_id,
            user,
            request_id,
            decision_token,
        )


def get_ability_reveal(
    fixture: GameFixture,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game.get_ability_reveal(
            session,
            user,
            fixture.game_session_id,
        )


def get_game_view(
    fixture: GameFixture,
    seat: int | None = None,
):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[
                fixture.acting_seat if seat is None else seat
            ],
        )
        assert user is not None
        return game.get_game_view(
            session,
            user,
            fixture.game_session_id,
        )


def hand_cards_by_position(
    fixture: GameFixture,
    seat: int | None = None,
) -> dict[int, GameCard]:
    with Session(engine) as session:
        cards = session.execute(
            select(GameCard).where(
                GameCard.game_session_id == fixture.game_session_id,
                GameCard.game_round_id == fixture.game_round_id,
                GameCard.owner_game_player_id == fixture.player_by_seat[
                    fixture.acting_seat if seat is None else seat
                ],
                GameCard.location == "Hand",
            ).order_by(GameCard.position)
        ).scalars().all()
        return {
            card.position: card
            for card in cards
        }


@pytest.mark.parametrize(
    "seats,acting_seat,expected_next_seat",
    [
        ((0, 1), 0, 1),
        ((0, 1), 1, 0),
        ((0, 1, 2), 1, 2),
        ((0, 1, 2), 2, 0),
        ((0, 1, 2, 3), 3, 0),
        ((0, 2, 3), 3, 0),
    ],
)
def test_replace_schedules_next_turn_clockwise(
    seats,
    acting_seat,
    expected_next_seat,
):
    with game_fixture(
        seats=seats,
        acting_seat=acting_seat,
        draw_pile_count=10,
    ) as fixture:
        outcome = replace(fixture, uuid.uuid4())
        assert outcome.status == "Accepted"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"
            assert game_session.state_revision == 6

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Playing"

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2

            completed_turn, next_turn = turns
            assert completed_turn.state == "Completed"
            assert completed_turn.ended_at is not None
            assert next_turn.state == "AwaitingAction"
            assert next_turn.turn_number == 2
            assert next_turn.game_player_id == fixture.player_by_seat[expected_next_seat]
            assert next_turn.main_card_id is None
            assert next_turn.main_card_source is None
            assert next_turn.deadline_at - next_turn.started_at == timedelta(seconds=90)

            active_turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn_count == 1

            main_card = session.get(GameCard, fixture.main_card_id)
            old_card = session.get(GameCard, fixture.old_card_id)
            assert main_card is not None
            assert old_card is not None
            assert main_card.location == "Hand"
            assert main_card.owner_game_player_id == fixture.player_by_seat[acting_seat]
            assert main_card.face_up is (fixture.main_card_source == "DiscardPile")
            assert old_card.location == "DiscardPile"
            assert old_card.face_up is True

            viewer = session.get(
                UserAccount,
                fixture.account_by_seat[acting_seat],
            )
            assert viewer is not None
            view = game.get_game_view(
                session,
                viewer,
                fixture.game_session_id,
            )
            assert view.phase == "PlayerTurn"
            assert view.active_turn is not None
            assert view.active_turn.turn_number == 2
            assert (
                view.active_turn.acting_account_id
                == fixture.account_by_seat[expected_next_seat]
            )
            assert view.discard_pile.top_card_value == fixture.old_card_value

            acting_player_view = next(
                player
                for player in view.players
                if player.account_id == fixture.account_by_seat[acting_seat]
            )
            replaced_card = next(
                card
                for card in acting_player_view.hand_cards
                if card.position == 0
            )
            assert replaced_card.face_up is False
            assert "value" not in replaced_card.model_dump()


def test_empty_draw_pile_settles_round_and_starts_next_round():
    with game_fixture(
        seats=(0, 1, 2),
        acting_seat=1,
        draw_pile_count=0,
        main_card_source="DrawPile",
    ) as fixture:
        outcome = replace(fixture, uuid.uuid4())
        assert outcome.status == "Accepted"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"
            assert game_session.state_revision == 6

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Completed"
            assert game_round.ended_at is not None

            game_results = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                ).order_by(GameRoundResult.game_player_id)
            ).scalars().all()
            assert len(game_results) == 3
            results_by_player_id = {
                result.game_player_id: result
                for result in game_results
            }
            assert results_by_player_id[
                fixture.player_by_seat[0]
            ].round_score == 6
            assert results_by_player_id[
                fixture.player_by_seat[1]
            ].round_score == 20
            assert results_by_player_id[
                fixture.player_by_seat[2]
            ].round_score == 14
            assert all(
                result.cabo_success is None
                for result in game_results
            )

            next_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.round_number == 2,
                )
            ).scalar_one()
            assert next_round.state == "RoundIntermission"
            assert next_round.ready_deadline_at is not None
            assert (
                next_round.starting_game_player_id
                == fixture.player_by_seat[0]
            )

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                )
            ).scalars().all()
            assert len(turns) == 1
            assert turns[0].state == "Completed"
            assert turns[0].ended_at is not None

            active_turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn_count == 0

            main_card = session.get(GameCard, fixture.main_card_id)
            old_card = session.get(GameCard, fixture.old_card_id)
            assert main_card is not None
            assert old_card is not None
            assert main_card.location == "Hand"
            assert main_card.face_up is False
            assert old_card.location == "DiscardPile"
            assert old_card.face_up is True

            card_in_new_round_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == next_round.id,
                )
            ).scalar_one()
            assert card_in_new_round_count == 0

        assert start_next_round(fixture).status == "Transitioned"

        with Session(engine) as session:
            next_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.round_number == 2,
                )
            ).scalar_one()
            assert next_round.state == "InitialReveal"
            assert next_round.ready_deadline_at is None
            assert next_round.initial_peek_deadline_at is not None

            card_in_new_round_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == next_round.id,
                )
            ).scalar_one()
            assert card_in_new_round_count > 0

        for seat in (0, 1, 2):
            with Session(engine) as session:
                viewer = session.get(
                    UserAccount,
                    fixture.account_by_seat[seat],
                )
                assert viewer is not None
                view = game.get_game_view(
                    session,
                    viewer,
                    fixture.game_session_id,
                )
                assert view.phase == "InitialPeek"
                assert view.active_turn is None
                assert view.initial_peek_deadline_at is not None
                assert view.draw_pile.card_count > 0

                acting_player_view = next(
                    player
                    for player in view.players
                    if player.account_id == fixture.account_by_seat[fixture.acting_seat]
                )
                for card in acting_player_view.hand_cards:
                    assert card.face_up is False
                    assert "value" not in card.model_dump()

                result = game.get_game_result(
                    session,
                    viewer,
                    fixture.game_session_id,
                )
                assert result.state == "Playing"
                assert result.active_round_number == 2
                assert result.latest_completed_round is not None
                assert result.latest_completed_round.round_number == 1
                assert len(result.previous_rounds) == 0
                assert result.winner_account_ids == []
                final_hand_by_account = {
                    player.account_id: player.final_hand_cards
                    for player in result.latest_completed_round.players
                }
                assert len(final_hand_by_account) == 3
                assert all(
                    len(cards) == 4
                    for cards in final_hand_by_account.values()
                )

                game_result_player = next(
                    player
                    for player in result.players
                    if player.account_id == fixture.account_by_seat[1]
                )
                assert game_result_player.game_total == 20

        with Session(engine) as session:
            user = session.get(
                UserAccount,
                fixture.account_by_seat[0],
            )
            assert user is not None
            rejection = game_command.draw_from_drawpile_command(
                session,
                user,
                fixture.game_session_id,
                uuid.uuid4(),
            )
            assert rejection.status == "Rejected"
            assert rejection.reason == "INVALID_GAME_STATE"


def test_same_request_replay_does_not_advance_twice():
    with game_fixture(draw_pile_count=10) as fixture:
        request_id = uuid.uuid4()
        first = replace(fixture, request_id)
        assert first.status == "Accepted"
        assert first.replayed is False

        second = replace(fixture, request_id)
        assert second.status == "Accepted"
        assert second.replayed is True

        with Session(engine) as session:
            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                )
            ).scalars().all()
            assert len(turns) == 2

            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            request_count = session.execute(
                select(func.count()).select_from(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == fixture.game_session_id,
                    GameCommandRequest.request_id == request_id,
                )
            ).scalar_one()
            assert request_count == 1


def test_new_request_after_completion_is_rejected():
    with game_fixture(draw_pile_count=10) as fixture:
        first = replace(fixture, uuid.uuid4())
        assert first.status == "Accepted"

        second = replace(fixture, uuid.uuid4())
        assert second.status == "Rejected"
        assert second.reason == "GAMETURN_STATE_ERROR"

        with Session(engine) as session:
            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                )
            ).scalars().all()
            assert len(turns) == 2

            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            request_count = session.execute(
                select(func.count()).select_from(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert request_count == 2


def test_scheduler_rejects_duplicate_advance():
    with game_fixture(draw_pile_count=10) as fixture:
        first = replace(fixture, uuid.uuid4())
        assert first.status == "Accepted"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            completed_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.state == "Completed",
                )
            ).scalar_one()

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None

            with pytest.raises(RuntimeError, match="active Turn"):
                game_turn.advance_turn_after_completion(
                    session,
                    game_session,
                    game_round,
                    completed_turn,
                )
            session.rollback()

        with Session(engine) as session:
            turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert turn_count == 2


def test_scheduler_failure_rolls_back_replace_and_request(monkeypatch):
    with game_fixture(draw_pile_count=10) as fixture:
        request_id = uuid.uuid4()

        def fail_scheduling(*args, **kwargs):
            raise RuntimeError("scheduler failure")

        monkeypatch.setattr(
            game_turn,
            "advance_turn_after_completion",
            fail_scheduling,
        )

        with pytest.raises(RuntimeError, match="scheduler failure"):
            replace(fixture, request_id)

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"
            assert game_session.state_revision == 5

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Playing"

            main_card = session.get(GameCard, fixture.main_card_id)
            old_card = session.get(GameCard, fixture.old_card_id)
            assert main_card is not None
            assert old_card is not None
            assert main_card.location == "PendingAction"
            assert old_card.location == "Hand"

            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn.state == "AwaitingCardDecision"

            turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert turn_count == 1

            request_count = session.execute(
                select(func.count()).select_from(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == fixture.game_session_id,
                    GameCommandRequest.request_id == request_id,
                )
            ).scalar_one()
            assert request_count == 0


def test_concurrent_replace_has_single_winner():
    with game_fixture(draw_pile_count=10) as fixture:
        barrier = threading.Barrier(2)
        results: list[tuple[str, str, str | None]] = []
        errors: list[BaseException] = []

        def worker(name: str, request_id: uuid.UUID) -> None:
            try:
                with Session(engine) as session:
                    user = session.get(
                        UserAccount,
                        fixture.account_by_seat[fixture.acting_seat],
                    )
                    assert user is not None
                    barrier.wait(timeout=10)
                    outcome = game_command.single_card_replace_command(
                        session,
                        user,
                        fixture.game_session_id,
                        request_id,
                        0,
                    )
                    results.append((name, outcome.status, outcome.reason))
            except BaseException as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=("first", uuid.uuid4())),
            threading.Thread(target=worker, args=("second", uuid.uuid4())),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)

        assert not any(thread.is_alive() for thread in threads)
        assert errors == []
        assert sorted(status for _, status, _ in results) == ["Accepted", "Rejected"]

        with Session(engine) as session:
            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[1].state == "AwaitingAction"

            active_turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn_count == 1

            request_statuses = session.execute(
                select(GameCommandRequest.status).where(
                    GameCommandRequest.game_session_id == fixture.game_session_id,
                )
            ).scalars().all()
            assert sorted(request_statuses) == ["Accepted", "Rejected"]


def test_partial_unique_index_rejects_second_active_turn():
    with game_fixture(draw_pile_count=10) as fixture:
        now = datetime.now(timezone.utc)
        with Session(engine) as session:
            session.add(
                GameTurn(
                    game_session_id=fixture.game_session_id,
                    game_round_id=fixture.game_round_id,
                    game_player_id=fixture.player_by_seat[fixture.acting_seat],
                    turn_number=2,
                    state="AwaitingAction",
                    started_at=now,
                    deadline_at=now + timedelta(seconds=90),
                )
            )
            with pytest.raises(IntegrityError):
                session.flush()
            session.rollback()

        with Session(engine) as session:
            active_turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn_count == 1


def test_discard_draw_pile_main_card_schedules_next_turn():
    with game_fixture(draw_pile_count=10) as fixture:
        outcome = discard(fixture, uuid.uuid4())
        assert outcome.status == "Accepted"
        assert outcome.replayed is False

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[0].main_card_id == fixture.main_card_id
            assert turns[1].state == "AwaitingAction"
            assert turns[1].game_player_id == fixture.player_by_seat[1]

            assert fixture.main_card_id is not None
            main_card = session.get(GameCard, fixture.main_card_id)
            old_card = session.get(GameCard, fixture.old_card_id)
            assert main_card is not None
            assert old_card is not None
            assert main_card.location == "DiscardPile"
            assert main_card.owner_game_player_id is None
            assert main_card.face_up is True
            assert main_card.position == 1
            assert old_card.location == "Hand"
            assert old_card.position == 0

            viewer = session.get(
                UserAccount,
                fixture.account_by_seat[0],
            )
            assert viewer is not None
            view = game.get_game_view(
                session,
                viewer,
                fixture.game_session_id,
            )
            assert view.phase == "PlayerTurn"
            assert view.discard_pile.top_card_value == 11


def test_discard_rejects_non_draw_pile_source():
    with game_fixture(main_card_source="DiscardPile") as fixture:
        request_id = uuid.uuid4()
        outcome = discard(fixture, request_id)
        assert outcome.status == "Rejected"
        assert outcome.reason == "INVALID_DISCARD_SOURCE"
        assert outcome.replayed is False

        replay = discard(fixture, request_id)
        assert replay.status == "Rejected"
        assert replay.reason == "INVALID_DISCARD_SOURCE"
        assert replay.replayed is True

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 5

            assert fixture.main_card_id is not None
            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "PendingAction"

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                )
            ).scalars().all()
            assert len(turns) == 1
            assert turns[0].state == "AwaitingCardDecision"

            request = session.execute(
                select(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == fixture.game_session_id,
                    GameCommandRequest.request_id == request_id,
                )
            ).scalar_one()
            assert request.status == "Rejected"
            assert request.result_payload == {
                "reason": "INVALID_DISCARD_SOURCE"
            }


def test_discard_last_draw_pile_card_settles_round():
    with game_fixture(draw_pile_count=0) as fixture:
        outcome = discard(fixture, uuid.uuid4())
        assert outcome.status == "Accepted"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Completed"
            assert game_round.ended_at is not None

            game_results = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                )
            ).scalars().all()
            assert len(game_results) == 2

            act_result = next(
                result
                for result in game_results
                if result.game_player_id == fixture.player_by_seat[0]
            )
            other_result = next(
                result
                for result in game_results
                if result.game_player_id == fixture.player_by_seat[1]
            )
            assert act_result.hand_sum == 13
            assert act_result.round_score == 13
            assert other_result.hand_sum == 10
            assert other_result.round_score == 10

            next_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.round_number == 2,
                )
            ).scalar_one()
            assert next_round.state == "RoundIntermission"
            assert next_round.ready_deadline_at is not None
            assert (
                next_round.starting_game_player_id
                == fixture.player_by_seat[1]
            )

            assert fixture.main_card_id is not None
            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "DiscardPile"
            assert main_card.face_up is True

            active_turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn_count == 0


def test_discard_same_request_replay_does_not_advance_twice():
    with game_fixture(draw_pile_count=10) as fixture:
        request_id = uuid.uuid4()
        first = discard(fixture, request_id)
        assert first.status == "Accepted"
        assert first.replayed is False

        second = discard(fixture, request_id)
        assert second.status == "Accepted"
        assert second.replayed is True

        with Session(engine) as session:
            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                )
            ).scalars().all()
            assert len(turns) == 2

            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            request_count = session.execute(
                select(func.count()).select_from(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == fixture.game_session_id,
                    GameCommandRequest.request_id == request_id,
                )
            ).scalar_one()
            assert request_count == 1


def test_concurrent_discard_has_single_winner():
    with game_fixture(draw_pile_count=10) as fixture:
        barrier = threading.Barrier(2)
        results: list[tuple[str, str, str | None]] = []
        errors: list[BaseException] = []

        def worker(name: str, request_id: uuid.UUID) -> None:
            try:
                with Session(engine) as session:
                    user = session.get(
                        UserAccount,
                        fixture.account_by_seat[fixture.acting_seat],
                    )
                    assert user is not None
                    barrier.wait(timeout=10)
                    outcome = game_command.discard_draw_pile_card_command(
                        session,
                        user,
                        fixture.game_session_id,
                        request_id,
                    )
                    results.append((name, outcome.status, outcome.reason))
            except BaseException as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=("first", uuid.uuid4())),
            threading.Thread(target=worker, args=("second", uuid.uuid4())),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)

        assert not any(thread.is_alive() for thread in threads)
        assert errors == []
        assert sorted(status for _, status, _ in results) == ["Accepted", "Rejected"]

        with Session(engine) as session:
            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[1].state == "AwaitingAction"

            request_statuses = session.execute(
                select(GameCommandRequest.status).where(
                    GameCommandRequest.game_session_id == fixture.game_session_id,
                )
            ).scalars().all()
            assert sorted(request_statuses) == ["Accepted", "Rejected"]


def test_consecutive_turns_advance_across_players():
    with game_fixture(
        seats=(0, 1, 2),
        acting_seat=0,
        draw_pile_count=10,
    ) as fixture:
        assert discard(fixture, uuid.uuid4()).status == "Accepted"

        draw_outcome = draw_from_drawpile(
            fixture,
            uuid.uuid4(),
            seat=1,
        )
        assert draw_outcome.draw_pile_result.value == 4

        assert discard(fixture, uuid.uuid4(), seat=1).status == "Accepted"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"
            assert game_session.state_revision == 8

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert [turn.turn_number for turn in turns] == [1, 2, 3]
            assert [turn.state for turn in turns] == [
                "Completed",
                "Completed",
                "AwaitingAction",
            ]
            assert turns[2].game_player_id == fixture.player_by_seat[2]

            active_turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn_count == 1


@pytest.mark.parametrize(
    "draw_pile_count,expected_actions",
    [
        (2, ["DrawFromDrawPile", "TakeFromDiscardPile", "CallCabo"]),
        (0, ["TakeFromDiscardPile", "CallCabo"]),
    ],
)
def test_decision_context_awaiting_action(
    draw_pile_count,
    expected_actions,
):
    with game_fixture(
        turn_state="AwaitingAction",
        draw_pile_count=draw_pile_count,
    ) as fixture:
        context = get_decision_context(fixture)

        assert context.decision_type == "ChooseAction"
        assert context.main_card is None
        assert context.legal_actions == expected_actions
        assert context.replace_targets == []
        assert context.turn_number == 1
        assert context.round_number == 1
        assert context.account_id == fixture.account_by_seat[fixture.acting_seat]
        assert context.deadline_at > context.server_time
        assert context.state_revision == 5


def test_decision_context_draw_pile_hides_main_card_value():
    with game_fixture() as fixture:
        context = get_decision_context(fixture)

        assert context.decision_type == "HandleMainCard"
        assert context.legal_actions == [
            "DiscardDrawPileCard",
            "SingleCardReplace",
            "MultiCardReplace",
            "UseSwap",
        ]
        assert context.main_card is not None
        main_card_data = context.main_card.model_dump()
        assert main_card_data == {"source": "DrawPile"}
        assert "value" not in main_card_data

        assert len(context.replace_targets) == 4
        for target in context.replace_targets:
            target_data = target.model_dump()
            assert set(target_data) == {
                "owner_account_id",
                "position",
                "face_up",
            }
            assert "value" not in target_data
            assert (
                target.owner_account_id
                == fixture.account_by_seat[fixture.acting_seat]
            )
            assert target.face_up is False
        assert [
            target.position for target in context.replace_targets
        ] == [0, 1, 2, 3]


def test_decision_context_discard_pile_exposes_public_value():
    with game_fixture(main_card_source="DiscardPile") as fixture:
        context = get_decision_context(fixture)

        assert context.decision_type == "HandleMainCard"
        assert context.legal_actions == [
            "SingleCardReplace",
            "MultiCardReplace",
        ]
        assert context.main_card is not None
        assert context.main_card.model_dump() == {
            "source": "DiscardPile",
            "value": 11,
        }


def test_decision_context_rejects_non_actor():
    with game_fixture(seats=(0, 1)) as fixture:
        with pytest.raises(exceptions.RequesterWrongException):
            get_decision_context(fixture, seat=1)


def test_decision_context_rejects_expired_turn():
    with game_fixture(
        deadline_offset=timedelta(seconds=-1),
    ) as fixture:
        with pytest.raises(exceptions.GameTurnTimeoutException):
            get_decision_context(fixture)


def test_timeout_awaiting_action_draws_and_discards():
    with game_fixture(
        turn_state="AwaitingAction",
        draw_pile_count=2,
        deadline_offset=timedelta(seconds=-1),
    ) as fixture:
        with Session(engine) as session:
            drawn_card_id = session.execute(
                select(GameCard.id).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.location == "DrawPile",
                ).order_by(GameCard.position).limit(1)
            ).scalar_one()

            result = game.expire_game_turn(
                session,
                fixture.game_session_id,
            )
            assert result.status == "Transitioned"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[0].main_card_id == drawn_card_id
            assert turns[0].main_card_source == "DrawPile"
            assert turns[1].state == "AwaitingAction"
            assert turns[1].game_player_id == fixture.player_by_seat[1]

            drawn_card = session.get(GameCard, drawn_card_id)
            assert drawn_card is not None
            assert drawn_card.location == "DiscardPile"
            assert drawn_card.face_up is True
            assert drawn_card.position == 1

            draw_pile_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.location == "DrawPile",
                )
            ).scalar_one()
            assert draw_pile_count == 1


def test_timeout_awaiting_draw_pile_decision_discards_main_card():
    with game_fixture(
        deadline_offset=timedelta(seconds=-1),
    ) as fixture:
        result = expire(fixture)
        assert result.status == "Transitioned"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            assert fixture.main_card_id is not None
            main_card = session.get(GameCard, fixture.main_card_id)
            old_card = session.get(GameCard, fixture.old_card_id)
            assert main_card is not None
            assert old_card is not None
            assert main_card.location == "DiscardPile"
            assert main_card.face_up is True
            assert main_card.position == 1
            assert old_card.location == "Hand"
            assert old_card.position == 0

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[1].state == "AwaitingAction"


def test_timeout_awaiting_discard_pile_decision_replaces_leftmost():
    with game_fixture(
        main_card_source="DiscardPile",
        deadline_offset=timedelta(seconds=-1),
    ) as fixture:
        result = expire(fixture)
        assert result.status == "Transitioned"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            assert fixture.main_card_id is not None
            main_card = session.get(GameCard, fixture.main_card_id)
            old_card = session.get(GameCard, fixture.old_card_id)
            assert main_card is not None
            assert old_card is not None
            assert main_card.location == "Hand"
            assert (
                main_card.owner_game_player_id
                == fixture.player_by_seat[fixture.acting_seat]
            )
            assert main_card.face_up is True
            assert main_card.position == 0
            assert old_card.location == "DiscardPile"
            assert old_card.face_up is True
            assert old_card.position == 1

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[1].state == "AwaitingAction"


def test_timeout_not_due_leaves_turn_unchanged():
    with game_fixture() as fixture:
        result = expire(fixture)
        assert result.status == "NotDue"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 5

            assert fixture.main_card_id is not None
            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "PendingAction"

            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn.state == "AwaitingCardDecision"

            turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert turn_count == 1


def test_timeout_not_applicable_after_round_left_playing():
    with game_fixture(draw_pile_count=0) as fixture:
        assert discard(fixture, uuid.uuid4()).status == "Accepted"

        result = expire(fixture)
        assert result.status == "NotApplicable"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Completed"

            active_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.state.in_(
                        ("RoundIntermission", "InitialReveal", "Playing",
                         "FinalTurns", "Settling")
                    ),
                )
            ).scalar_one()
            assert active_round.round_number == 2
            assert active_round.state == "RoundIntermission"


def test_multi_replace_success_freezes_then_commits_at_chosen_position():
    with game_fixture(
        acting_hand_values=(5, 5, 2, 3),
        draw_pile_count=10,
    ) as fixture:
        outcome = multi_replace(
            fixture,
            uuid.uuid4(),
            [1, 0],
        )
        assert outcome.status == "Accepted"
        assert outcome.replayed is False

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn.state == "AwaitingPlacement"
            assert active_turn.main_card_id == fixture.main_card_id

            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == active_turn.id,
                )
            ).scalar_one()
            assert replace_row.outcome == "Success"
            assert replace_row.penalty_card_id is None
            assert replace_row.main_card_side is None
            assert replace_row.penalty_card_side is None
            assert replace_row.new_card_position is None
            assert replace_row.committed_at is None

            selected_cards = session.execute(
                select(GameCard).where(
                    GameCard.id.in_([
                        uuid.UUID(card_id)
                        for card_id in replace_row.selected_card_ids
                    ])
                )
            ).scalars().all()
            assert sorted(
                card.position for card in selected_cards
            ) == [0, 1]
            assert all(card.location == "Hand" for card in selected_cards)
            assert all(card.face_up is False for card in selected_cards)

            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "PendingAction"

            draw_pile_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.location == "DrawPile",
                )
            ).scalar_one()
            assert draw_pile_count == 10

        with Session(engine) as session:
            other_user = session.get(
                UserAccount,
                fixture.account_by_seat[1],
            )
            assert other_user is not None
            public_view = game.get_game_view(
                session,
                other_user,
                fixture.game_session_id,
            )
            acting_view = next(
                player
                for player in public_view.players
                if player.account_id == fixture.account_by_seat[0]
            )
            assert [card.position for card in acting_view.hand_cards] == [
                0,
                1,
                2,
                3,
            ]
            assert all(card.face_up is False for card in acting_view.hand_cards)
            assert all(
                "value" not in card.model_dump()
                for card in acting_view.hand_cards
            )
            assert public_view.draw_pile.card_count == 10

        context = get_decision_context(fixture)
        assert context.decision_type == "HandleReplacePlacement"
        assert context.legal_actions == ["ChooseNewCardPosition"]
        assert context.replace_placement is not None
        assert context.replace_placement.task == "ChooseNewCardPosition"
        assert context.replace_placement.candidate_positions == [0, 1]
        assert [
            target.position for target in context.replace_targets
        ] == [0, 1]
        assert all(
            "value" not in target.model_dump()
            for target in context.replace_targets
        )

        decision_token = context.replace_placement.decision_token
        completion = complete_placement(
            fixture,
            uuid.uuid4(),
            decision_token,
            {
                "kind": "NewCardPosition",
                "position": 1,
            },
        )
        assert completion.status == "Accepted"
        assert completion.replayed is False

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 7

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[0].ended_at is not None
            assert turns[1].state == "AwaitingAction"
            assert turns[1].game_player_id == fixture.player_by_seat[1]

            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == turns[0].id,
                )
            ).scalar_one()
            assert replace_row.committed_at is not None
            assert replace_row.new_card_position == 1

            selected_cards = session.execute(
                select(GameCard).where(
                    GameCard.id.in_([
                        uuid.UUID(card_id)
                        for card_id in replace_row.selected_card_ids
                    ])
                )
            ).scalars().all()
            assert all(card.location == "DiscardPile" for card in selected_cards)
            assert all(card.face_up is True for card in selected_cards)

            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "Hand"
            assert main_card.owner_game_player_id == (
                fixture.player_by_seat[fixture.acting_seat]
            )
            assert main_card.face_up is False
            assert main_card.position == 0

            remaining_hand = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                ).order_by(GameCard.position)
            ).scalars().all()
            assert [
                card.position for card in remaining_hand
            ] == [0, 1, 2]
            assert [
                card.id for card in remaining_hand
            ] == [
                main_card.id,
                remaining_hand[1].id,
                remaining_hand[2].id,
            ]
            assert remaining_hand[1].face_up is False
            assert remaining_hand[2].face_up is False


def test_multi_replace_two_card_mismatch_inserts_main_card_without_penalty():
    with game_fixture(
        acting_hand_values=(5, 7, 2, 3),
        draw_pile_count=10,
    ) as fixture:
        assert multi_replace(
            fixture,
            uuid.uuid4(),
            [0, 1],
        ).status == "Accepted"

        with Session(engine) as session:
            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn.state == "AwaitingPlacement"
            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == active_turn.id,
                )
            ).scalar_one()
            assert replace_row.outcome == "Mismatch"
            assert replace_row.penalty_card_id is None

        context = get_decision_context(fixture)
        assert context.decision_type == "HandleReplacePlacement"
        assert context.legal_actions == ["ChooseMainCardSide"]
        assert context.replace_placement is not None
        assert context.replace_placement.task == "ChooseMainCardSide"
        assert context.replace_placement.candidate_positions == []
        assert context.replace_placement.main_card_side is None

        completion = complete_placement(
            fixture,
            uuid.uuid4(),
            context.replace_placement.decision_token,
            {
                "kind": "MainCardSide",
                "side": "Left",
            },
        )
        assert completion.status == "Accepted"

        with Session(engine) as session:
            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[1].state == "AwaitingAction"

            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == turns[0].id,
                )
            ).scalar_one()
            assert replace_row.committed_at is not None
            assert replace_row.main_card_side == "Left"
            assert replace_row.penalty_card_id is None
            assert replace_row.penalty_card_side is None

            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.position == 0
            assert main_card.face_up is False

            hand_cards = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                ).order_by(GameCard.position)
            ).scalars().all()
            assert [card.position for card in hand_cards] == [0, 1, 2, 3, 4]
            assert [card.value for card in hand_cards] == [11, 5, 7, 2, 3]
            assert hand_cards[1].face_up is True
            assert hand_cards[2].face_up is True
            assert hand_cards[3].face_up is False
            assert hand_cards[4].face_up is False


def test_multi_replace_three_card_mismatch_rotates_token_and_inserts_penalty():
    with game_fixture(
        acting_hand_values=(5, 7, 2, 3),
        draw_pile_count=2,
    ) as fixture:
        assert multi_replace(
            fixture,
            uuid.uuid4(),
            [0, 1, 2],
        ).status == "Accepted"

        with Session(engine) as session:
            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn.state == "AwaitingPlacement"
            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == active_turn.id,
                )
            ).scalar_one()
            assert replace_row.outcome == "Mismatch"
            assert replace_row.penalty_card_id is not None
            assert replace_row.main_card_side is None
            assert replace_row.penalty_card_side is None

            penalty_card = session.get(GameCard, replace_row.penalty_card_id)
            assert penalty_card is not None
            assert penalty_card.location == "DrawPile"
            assert penalty_card.face_up is False

            draw_pile_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.location == "DrawPile",
                )
            ).scalar_one()
            assert draw_pile_count == 2

        first_context = get_decision_context(fixture)
        assert first_context.replace_placement is not None
        assert first_context.replace_placement.task == "ChooseMainCardSide"
        first_token = first_context.replace_placement.decision_token

        main_side_request_id = uuid.uuid4()
        first_completion = complete_placement(
            fixture,
            main_side_request_id,
            first_token,
            {
                "kind": "MainCardSide",
                "side": "Right",
            },
        )
        assert first_completion.status == "Accepted"

        second_context = get_decision_context(fixture)
        assert second_context.decision_type == "HandleReplacePlacement"
        assert second_context.legal_actions == ["ChoosePenaltyCardSide"]
        assert second_context.replace_placement is not None
        assert second_context.replace_placement.task == "ChoosePenaltyCardSide"
        assert second_context.replace_placement.main_card_side == "Right"
        assert second_context.replace_placement.decision_token != first_token
        second_token = second_context.replace_placement.decision_token

        replay = complete_placement(
            fixture,
            main_side_request_id,
            first_token,
            {
                "kind": "MainCardSide",
                "side": "Right",
            },
        )
        assert replay.status == "Accepted"
        assert replay.replayed is True

        stale = complete_placement(
            fixture,
            uuid.uuid4(),
            first_token,
            {
                "kind": "PenaltyCardSide",
                "side": "Left",
            },
        )
        assert stale.status == "Rejected"
        assert stale.reason == "REPLACE_DECISION_STALE"

        with Session(engine) as session:
            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn.state == "AwaitingPlacement"
            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == active_turn.id,
                )
            ).scalar_one()
            assert replace_row.main_card_side == "Right"
            assert replace_row.penalty_card_side is None
            assert replace_row.committed_at is None

        final_completion = complete_placement(
            fixture,
            uuid.uuid4(),
            second_token,
            {
                "kind": "PenaltyCardSide",
                "side": "Left",
            },
        )
        assert final_completion.status == "Accepted"

        with Session(engine) as session:
            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[0].extra_penalty_points == 0
            assert turns[1].state == "AwaitingAction"

            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == turns[0].id,
                )
            ).scalar_one()
            assert replace_row.main_card_side == "Right"
            assert replace_row.penalty_card_side == "Left"
            assert replace_row.committed_at is not None

            main_card = session.get(GameCard, fixture.main_card_id)
            penalty_card = session.get(GameCard, replace_row.penalty_card_id)
            assert main_card is not None
            assert penalty_card is not None
            assert main_card.location == "Hand"
            assert penalty_card.location == "Hand"
            assert main_card.face_up is False
            assert penalty_card.face_up is False
            assert main_card.position == 5
            assert penalty_card.position == 0

            hand_cards = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                ).order_by(GameCard.position)
            ).scalars().all()
            assert [card.position for card in hand_cards] == [
                0,
                1,
                2,
                3,
                4,
                5,
            ]
            assert [card.value for card in hand_cards] == [
                4,
                5,
                7,
                2,
                3,
                11,
            ]
            assert [card.face_up for card in hand_cards] == [
                False,
                True,
                True,
                True,
                False,
                False,
            ]

            draw_pile_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.location == "DrawPile",
                )
            ).scalar_one()
            assert draw_pile_count == 1


def test_multi_replace_last_main_card_three_card_mismatch_applies_house_rule():
    with game_fixture(
        acting_hand_values=(5, 7, 2, 3),
        draw_pile_count=0,
    ) as fixture:
        outcome = multi_replace(
            fixture,
            uuid.uuid4(),
            [0, 1, 2],
        )
        assert outcome.status == "Accepted"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Completed"
            assert game_round.ended_at is not None

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalars().all()
            assert len(turns) == 1
            assert turns[0].state == "Completed"
            assert turns[0].ended_at is not None
            assert turns[0].extra_penalty_points == 10

            round_result = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                    GameRoundResult.game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                )
            ).scalar_one()
            assert round_result.hand_sum == 17
            assert round_result.round_score == 27
            assert round_result.extra_penalty_points == 10
            assert round_result.game_total_after == 27

            next_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.round_number == 2,
                )
            ).scalar_one()
            assert next_round.state == "RoundIntermission"
            assert next_round.ready_deadline_at is not None

            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == turns[0].id,
                )
            ).scalar_one()
            assert replace_row.outcome == "Mismatch"
            assert replace_row.penalty_card_id is None
            assert replace_row.main_card_side is None
            assert replace_row.penalty_card_side is None
            assert replace_row.new_card_position is None
            assert replace_row.committed_at is not None

            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "DiscardPile"
            assert main_card.face_up is True
            assert main_card.position == 1

            selected_cards = session.execute(
                select(GameCard).where(
                    GameCard.id.in_([
                        uuid.UUID(card_id)
                        for card_id in replace_row.selected_card_ids
                    ])
                )
            ).scalars().all()
            assert all(card.location == "Hand" for card in selected_cards)
            assert all(card.face_up is True for card in selected_cards)
            assert sorted(
                card.position for card in selected_cards
            ) == [0, 1, 2]

            hand_cards = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                ).order_by(GameCard.position)
            ).scalars().all()
            assert len(hand_cards) == 4
            assert [card.value for card in hand_cards] == [5, 7, 2, 3]

            active_turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn_count == 0


def test_timeout_awaiting_placement_success_defaults_to_leftmost_selected():
    with game_fixture(
        acting_hand_values=(2, 5, 5, 3),
        draw_pile_count=10,
    ) as fixture:
        assert multi_replace(
            fixture,
            uuid.uuid4(),
            [2, 1],
        ).status == "Accepted"

        with Session(engine) as session:
            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            expired_at = datetime.now(timezone.utc)
            active_turn.started_at = (
                expired_at - timedelta(seconds=120)
            )
            active_turn.deadline_at = (
                expired_at - timedelta(seconds=1)
            )
            session.commit()

        result = expire(fixture)
        assert result.status == "Transitioned"

        with Session(engine) as session:
            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[1].state == "AwaitingAction"

            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == turns[0].id,
                )
            ).scalar_one()
            assert replace_row.new_card_position == 1
            assert replace_row.committed_at is not None

            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "Hand"
            assert main_card.position == 1
            assert main_card.face_up is False

            hand_cards = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                ).order_by(GameCard.position)
            ).scalars().all()
            assert [card.position for card in hand_cards] == [0, 1, 2]
            assert [card.value for card in hand_cards] == [2, 11, 3]


def test_timeout_awaiting_placement_penalty_uses_left_and_settles():
    with game_fixture(
        acting_hand_values=(5, 7, 2, 3),
        draw_pile_count=1,
    ) as fixture:
        assert multi_replace(
            fixture,
            uuid.uuid4(),
            [0, 1, 2],
        ).status == "Accepted"

        with Session(engine) as session:
            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == active_turn.id,
                )
            ).scalar_one()
            penalty_card_id = replace_row.penalty_card_id
            assert penalty_card_id is not None

            draw_pile_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.location == "DrawPile",
                )
            ).scalar_one()
            assert draw_pile_count == 1

            expired_at = datetime.now(timezone.utc)
            active_turn.started_at = (
                expired_at - timedelta(seconds=120)
            )
            active_turn.deadline_at = (
                expired_at - timedelta(seconds=1)
            )
            session.commit()

        result = expire(fixture)
        assert result.status == "Transitioned"

        with Session(engine) as session:
            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Completed"
            assert game_round.ended_at is not None

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalars().all()
            assert len(turns) == 1
            assert turns[0].state == "Completed"
            assert turns[0].extra_penalty_points == 0

            round_results = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                )
            ).scalars().all()
            assert len(round_results) == 2

            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == turns[0].id,
                )
            ).scalar_one()
            assert replace_row.main_card_side == "Left"
            assert replace_row.penalty_card_side == "Left"
            assert replace_row.committed_at is not None

            main_card = session.get(GameCard, fixture.main_card_id)
            penalty_card = session.get(GameCard, penalty_card_id)
            assert main_card is not None
            assert penalty_card is not None
            assert main_card.location == "Hand"
            assert penalty_card.location == "Hand"
            assert main_card.position == 1
            assert penalty_card.position == 0
            assert main_card.face_up is False
            assert penalty_card.face_up is False

            hand_cards = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                ).order_by(GameCard.position)
            ).scalars().all()
            assert [card.position for card in hand_cards] == [
                0,
                1,
                2,
                3,
                4,
                5,
            ]
            assert [card.face_up for card in hand_cards] == [
                False,
                False,
                True,
                True,
                True,
                False,
            ]

            draw_pile_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.location == "DrawPile",
                )
            ).scalar_one()
            assert draw_pile_count == 0

            active_turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn_count == 0


def test_multi_replace_replay_freezes_only_once():
    with game_fixture(
        acting_hand_values=(5, 5, 2, 3),
        draw_pile_count=10,
    ) as fixture:
        request_id = uuid.uuid4()
        first = multi_replace(fixture, request_id, [0, 1])
        assert first.status == "Accepted"
        assert first.replayed is False

        first_context = get_decision_context(fixture)
        assert first_context.replace_placement is not None
        first_token = first_context.replace_placement.decision_token

        second = multi_replace(fixture, request_id, [0, 1])
        assert second.status == "Accepted"
        assert second.replayed is True

        second_context = get_decision_context(fixture)
        assert second_context.replace_placement is not None
        assert second_context.replace_placement.decision_token == first_token

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            replace_count = session.execute(
                select(func.count()).select_from(GameTurnReplace).where(
                    GameTurnReplace.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert replace_count == 1

            request_count = session.execute(
                select(func.count()).select_from(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == fixture.game_session_id,
                    GameCommandRequest.request_id == request_id,
                )
            ).scalar_one()
            assert request_count == 1


def test_multi_replace_rejects_unknown_target_positions():
    with game_fixture(
        acting_hand_values=(5, 5, 2, 3),
        draw_pile_count=10,
    ) as fixture:
        outcome = multi_replace(
            fixture,
            uuid.uuid4(),
            [0, 9],
        )
        assert outcome.status == "Rejected"
        assert outcome.reason == "INVALID_REPLACE_TARGETS"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == 5

            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn.state == "AwaitingCardDecision"

            replace_count = session.execute(
                select(func.count()).select_from(GameTurnReplace).where(
                    GameTurnReplace.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert replace_count == 0


def test_decision_context_omits_multi_replace_with_single_hand_card():
    with game_fixture(draw_pile_count=10) as fixture:
        with Session(engine) as session:
            session.execute(
                delete(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                    GameCard.position.in_([1, 2, 3]),
                )
            )
            session.commit()

        context = get_decision_context(fixture)
        assert context.legal_actions == [
            "DiscardDrawPileCard",
            "SingleCardReplace",
            "UseSwap",
        ]

        outcome = multi_replace(
            fixture,
            uuid.uuid4(),
            [0, 1],
        )
        assert outcome.status == "Rejected"
        assert outcome.reason == "INVALID_REPLACE_TARGETS"


def test_timeout_awaiting_placement_preserves_confirmed_main_side():
    with game_fixture(
        acting_hand_values=(5, 7, 2, 3),
        draw_pile_count=2,
    ) as fixture:
        assert multi_replace(
            fixture,
            uuid.uuid4(),
            [0, 1, 2],
        ).status == "Accepted"

        context = get_decision_context(fixture)
        assert context.replace_placement is not None
        assert context.replace_placement.task == "ChooseMainCardSide"

        primary = complete_placement(
            fixture,
            uuid.uuid4(),
            context.replace_placement.decision_token,
            {
                "kind": "MainCardSide",
                "side": "Right",
            },
        )
        assert primary.status == "Accepted"

        with Session(engine) as session:
            active_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            expired_at = datetime.now(timezone.utc)
            active_turn.started_at = (
                expired_at - timedelta(seconds=120)
            )
            active_turn.deadline_at = (
                expired_at - timedelta(seconds=1)
            )
            session.commit()

        result = expire(fixture)
        assert result.status == "Transitioned"

        with Session(engine) as session:
            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[1].state == "AwaitingAction"

            replace_row = session.execute(
                select(GameTurnReplace).where(
                    GameTurnReplace.game_turn_id == turns[0].id,
                )
            ).scalar_one()
            assert replace_row.main_card_side == "Right"
            assert replace_row.penalty_card_side == "Left"
            assert replace_row.committed_at is not None

            main_card = session.get(GameCard, fixture.main_card_id)
            penalty_card = session.get(GameCard, replace_row.penalty_card_id)
            assert main_card is not None
            assert penalty_card is not None
            assert main_card.position == 5
            assert penalty_card.position == 0

            hand_cards = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                ).order_by(GameCard.position)
            ).scalars().all()
            assert [card.value for card in hand_cards] == [4, 5, 7, 2, 3, 11]
            assert [card.face_up for card in hand_cards] == [
                False,
                True,
                True,
                True,
                False,
                False,
            ]


def get_current_action_private_view(fixture: GameFixture):
    with Session(engine) as session:
        user = session.get(
            UserAccount,
            fixture.account_by_seat[fixture.acting_seat],
        )
        assert user is not None
        return game.get_current_action_private_view(
            session,
            user,
            fixture.game_session_id,
        )


def test_peek_flow_reveals_secret_only_to_actor():
    with game_fixture(main_card_value=7) as fixture:
        context = get_decision_context(fixture)
        assert context.legal_actions == [
            "DiscardDrawPileCard",
            "SingleCardReplace",
            "MultiCardReplace",
            "UsePeek",
        ]

        outcome = discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Peek",
        )
        assert outcome.status == "Accepted"

        with Session(engine) as session:
            game_turn_row = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert game_turn_row.state == "AwaitingAbilityTarget"

            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_turn_id == game_turn_row.id,
                    GameTurnAbility.ended_at.is_(None),
                )
            ).scalar_one()
            assert ability.ability_type == "Peek"
            assert ability.source_card_id == fixture.main_card_id
            assert ability.target_card_id is None
            assert ability.confirmed_at is None
            assert ability.ability_deadline_at <= game_turn_row.deadline_at

            game_session_row = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session_row is not None
            assert game_session_row.state_revision == 6

            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "DiscardPile"
            assert main_card.face_up is True

            target_card = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                    GameCard.position == 1,
                )
            ).scalar_one()

        other_view_before_confirmation = get_game_view(fixture, seat=1)
        assert other_view_before_confirmation.active_ability is None

        ability_context = get_decision_context(fixture)
        assert ability_context.decision_type == "ChooseAbilityTarget"
        assert ability_context.legal_actions == [
            "ConfirmPeekTarget",
            "EndAbility",
            "UndoAbilityDiscard",
        ]
        assert ability_context.ability_targets is not None
        assert ability_context.ability_targets.ability_type == "Peek"
        assert [
            target.position
            for target in ability_context.ability_targets.peek_candidates
        ] == [0, 1, 2, 3]
        for target in ability_context.ability_targets.peek_candidates:
            target_data = target.model_dump()
            assert set(target_data) == {
                "owner_account_id",
                "position",
                "face_up",
            }
            assert "value" not in target_data

        decision_token = ability_context.ability_targets.decision_token
        confirm_outcome = confirm_ability_target(
            fixture,
            uuid.uuid4(),
            decision_token,
            {"kind": "PeekTarget", "position": 1},
        )
        assert confirm_outcome.status == "Accepted"

        with Session(engine) as session:
            confirmed_turn = session.get(GameTurn, game_turn_row.id)
            assert confirmed_turn is not None
            assert confirmed_turn.state == "AwaitingRevealConfirmation"

            confirmed_ability = session.get(GameTurnAbility, ability.id)
            assert confirmed_ability is not None
            assert confirmed_ability.target_card_id == target_card.id
            assert confirmed_ability.confirmed_at is not None
            assert confirmed_ability.ended_at is None

            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "DiscardPile"
            assert main_card.face_up is True

        other_view_after_confirmation = get_game_view(fixture, seat=1)
        assert other_view_after_confirmation.active_ability is not None
        public_ability = other_view_after_confirmation.active_ability
        assert public_ability.ability_type == "Peek"
        assert (
            public_ability.target_owner_account_id
            == fixture.account_by_seat[fixture.acting_seat]
        )
        assert public_ability.target_position == 1
        public_ability_data = public_ability.model_dump()
        assert "value" not in public_ability_data
        assert "ability_deadline_at" not in public_ability_data

        reveal_context = get_decision_context(fixture)
        assert reveal_context.decision_type == "ObserveAbilityReveal"
        assert reveal_context.legal_actions == ["EndAbility"]
        assert reveal_context.ability_reveal is not None
        assert reveal_context.ability_reveal.target_position == 1
        assert "value" not in reveal_context.ability_reveal.model_dump()

        reveal = get_ability_reveal(fixture)
        assert reveal.ability_type == "Peek"
        assert reveal.target_position == 1
        assert reveal.value == target_card.value
        assert reveal.reveal_deadline_at <= confirmed_ability.ability_deadline_at

        with pytest.raises(exceptions.RequesterWrongException):
            get_ability_reveal(fixture, seat=1)

        end_outcome = end_ability(
            fixture,
            uuid.uuid4(),
            decision_token,
        )
        assert end_outcome.status == "Accepted"

        with Session(engine) as session:
            ended_turn = session.get(GameTurn, game_turn_row.id)
            assert ended_turn is not None
            assert ended_turn.state == "Completed"
            assert ended_turn.ended_at is not None

            ended_ability = session.get(GameTurnAbility, ability.id)
            assert ended_ability is not None
            assert ended_ability.ended_at is not None

            active_turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalars().all()
            assert len(active_turns) == 1
            assert active_turns[0].state == "AwaitingAction"

            revealed_target = session.get(GameCard, target_card.id)
            assert revealed_target is not None
            assert revealed_target.face_up is False

        assert get_game_view(fixture, seat=1).active_ability is None


def test_spy_public_target_and_private_value_are_separated():
    with game_fixture(main_card_value=9) as fixture:
        initial_context = get_decision_context(fixture)
        assert "UseSpy" in initial_context.legal_actions
        assert "UsePeek" not in initial_context.legal_actions

        outcome = discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Spy",
        )
        assert outcome.status == "Accepted"

        ability_context = get_decision_context(fixture)
        assert ability_context.ability_targets is not None
        assert ability_context.ability_targets.spy_candidates
        assert all(
            target.owner_account_id
            != fixture.account_by_seat[fixture.acting_seat]
            for target in ability_context.ability_targets.spy_candidates
        )
        assert all(
            target.face_up is False
            for target in ability_context.ability_targets.spy_candidates
        )

        target_owner_account_id = fixture.account_by_seat[1]
        target_value = hand_cards_by_position(fixture, seat=1)[2].value
        confirm_outcome = confirm_ability_target(
            fixture,
            uuid.uuid4(),
            ability_context.ability_targets.decision_token,
            {
                "kind": "SpyTarget",
                "owner_account_id": target_owner_account_id,
                "position": 2,
            },
        )
        assert confirm_outcome.status == "Accepted"

        target_view = get_game_view(fixture, seat=1)
        assert target_view.active_ability is not None
        assert (
            target_view.active_ability.target_owner_account_id
            == target_owner_account_id
        )
        assert target_view.active_ability.target_position == 2
        assert "value" not in target_view.active_ability.model_dump()

        reveal = get_ability_reveal(fixture)
        assert reveal.ability_type == "Spy"
        assert reveal.target_owner_account_id == target_owner_account_id
        assert reveal.target_position == 2
        assert reveal.value == target_value

        with pytest.raises(exceptions.RequesterWrongException):
            get_ability_reveal(fixture, seat=1)

        undo_outcome = undo_ability_discard(
            fixture,
            uuid.uuid4(),
            ability_context.ability_targets.decision_token,
        )
        assert undo_outcome.status == "Rejected"
        assert undo_outcome.reason == "ABILITY_UNDO_NOT_ALLOWED"


def test_swap_moves_cards_and_preserves_face_state():
    with game_fixture(main_card_value=11) as fixture:
        with Session(engine) as session:
            own_card = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                    GameCard.position == 0,
                )
            ).scalar_one()
            own_card.face_up = True
            session.commit()

            own_card_id = own_card.id
            own_card_value = own_card.value

            other_card = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[1],
                    GameCard.location == "Hand",
                    GameCard.position == 1,
                )
            ).scalar_one()
            other_card_id = other_card.id
            other_card_value = other_card.value

        context = get_decision_context(fixture)
        assert "UseSwap" in context.legal_actions

        assert discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Swap",
        ).status == "Accepted"

        ability_context = get_decision_context(fixture)
        assert ability_context.ability_targets is not None
        assert ability_context.ability_targets.ability_type == "Swap"
        assert [
            target.position
            for target in ability_context.ability_targets.swap_own_candidates
        ] == [0, 1, 2, 3]
        assert [
            target.position
            for target in ability_context.ability_targets.swap_other_candidates
        ] == [0, 1, 2, 3]

        confirm_outcome = confirm_ability_target(
            fixture,
            uuid.uuid4(),
            ability_context.ability_targets.decision_token,
            {
                "kind": "SwapTargets",
                "own_position": 0,
                "other_owner_account_id": fixture.account_by_seat[1],
                "other_position": 1,
            },
        )
        assert confirm_outcome.status == "Accepted"

        with Session(engine) as session:
            swapped_own_card = session.get(GameCard, own_card_id)
            swapped_other_card = session.get(GameCard, other_card_id)
            assert swapped_own_card is not None
            assert swapped_other_card is not None

            assert (
                swapped_own_card.owner_game_player_id
                == fixture.player_by_seat[1]
            )
            assert swapped_own_card.position == 1
            assert swapped_own_card.face_up is True
            assert swapped_own_card.value == own_card_value

            assert (
                swapped_other_card.owner_game_player_id
                == fixture.player_by_seat[fixture.acting_seat]
            )
            assert swapped_other_card.position == 0
            assert swapped_other_card.face_up is False
            assert swapped_other_card.value == other_card_value

            completed_turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.state == "Completed",
                )
            ).scalars().all()
            assert len(completed_turns) == 1

            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_turn_id == completed_turns[0].id,
                )
            ).scalar_one()
            assert ability.ability_type == "Swap"
            assert ability.confirmed_at is not None
            assert ability.ended_at is not None
            assert ability.target_card_id == own_card_id
            assert ability.secondary_target_card_id == other_card_id
            assert (
                ability.ability_deadline_at
                == completed_turns[0].deadline_at
            )

            active_turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalars().all()
            assert len(active_turns) == 1
            assert active_turns[0].state == "AwaitingAction"

        assert get_game_view(fixture, seat=1).active_ability is None


def test_ability_rejects_wrong_card_value_and_stale_token():
    with game_fixture(main_card_value=8) as fixture:
        outcome = discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Spy",
        )
        assert outcome.status == "Rejected"
        assert outcome.reason == "INVALID_ABILITY_CARD"

        with Session(engine) as session:
            game_turn_row = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert game_turn_row.state == "AwaitingCardDecision"

        assert discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Peek",
        ).status == "Accepted"

        ability_context = get_decision_context(fixture)
        assert ability_context.ability_targets is not None

        stale_outcome = confirm_ability_target(
            fixture,
            uuid.uuid4(),
            uuid.uuid4(),
            {"kind": "PeekTarget", "position": 1},
        )
        assert stale_outcome.status == "Rejected"
        assert stale_outcome.reason == "ABILITY_DECISION_STALE"

        wrong_kind_outcome = confirm_ability_target(
            fixture,
            uuid.uuid4(),
            ability_context.ability_targets.decision_token,
            {
                "kind": "SpyTarget",
                "owner_account_id": fixture.account_by_seat[1],
                "position": 1,
            },
        )
        assert wrong_kind_outcome.status == "Rejected"
        assert wrong_kind_outcome.reason == "INVALID_ABILITY_TARGET"

        assert end_ability(
            fixture,
            uuid.uuid4(),
            ability_context.ability_targets.decision_token,
        ).status == "Accepted"


def test_peek_requires_face_down_own_target_and_legal_candidate():
    with game_fixture(main_card_value=7) as fixture:
        with Session(engine) as session:
            own_cards = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                )
            ).scalars().all()
            for card in own_cards:
                card.face_up = True
            session.commit()

        context = get_decision_context(fixture)
        assert "UsePeek" not in context.legal_actions

        outcome = discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Peek",
        )
        assert outcome.status == "Rejected"
        assert outcome.reason == "NO_LEGAL_ABILITY_TARGET"


def test_ability_undo_restores_same_main_card_once_per_turn():
    with game_fixture(main_card_value=7) as fixture:
        assert discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Peek",
        ).status == "Accepted"

        ability_context = get_decision_context(fixture)
        assert ability_context.legal_actions == [
            "ConfirmPeekTarget",
            "EndAbility",
            "UndoAbilityDiscard",
        ]
        assert ability_context.ability_targets is not None
        first_decision_token = ability_context.ability_targets.decision_token

        with Session(engine) as session:
            first_ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_session_id == fixture.game_session_id,
                    GameTurnAbility.ended_at.is_(None),
                )
            ).scalar_one()
            first_ability_id = first_ability.id

            original_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            original_turn_deadline = original_turn.deadline_at

        undo_outcome = undo_ability_discard(
            fixture,
            uuid.uuid4(),
            first_decision_token,
        )
        assert undo_outcome.status == "Accepted"

        with Session(engine) as session:
            restored_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert restored_turn.state == "AwaitingCardDecision"
            assert restored_turn.deadline_at == original_turn_deadline

            undone_ability = session.get(GameTurnAbility, first_ability_id)
            assert undone_ability is not None
            assert undone_ability.undone_at is not None
            assert undone_ability.ended_at is not None

            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "PendingAction"
            assert main_card.face_up is False

            top_discard = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.location == "DiscardPile",
                ).order_by(GameCard.position.desc()).limit(1)
            ).scalar_one()
            assert top_discard.value == 3

        assert get_current_action_private_view(fixture).value == 7

        restored_context = get_decision_context(fixture)
        assert "UsePeek" in restored_context.legal_actions

        assert discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Peek",
        ).status == "Accepted"

        second_context = get_decision_context(fixture)
        assert second_context.ability_targets is not None
        assert second_context.legal_actions == [
            "ConfirmPeekTarget",
            "EndAbility",
        ]

        with Session(engine) as session:
            ability_rows = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_session_id == fixture.game_session_id,
                ).order_by(GameTurnAbility.sequence)
            ).scalars().all()
            assert [row.sequence for row in ability_rows] == [1, 2]
            assert ability_rows[0].undone_at is not None
            assert ability_rows[1].undone_at is None
            assert ability_rows[1].source_card_id == fixture.main_card_id

        second_undo_outcome = undo_ability_discard(
            fixture,
            uuid.uuid4(),
            second_context.ability_targets.decision_token,
        )
        assert second_undo_outcome.status == "Rejected"
        assert second_undo_outcome.reason == "ABILITY_UNDO_NOT_ALLOWED"


def test_ability_undo_rejects_changed_discard_top():
    with game_fixture(main_card_value=7) as fixture:
        assert discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Peek",
        ).status == "Accepted"

        ability_context = get_decision_context(fixture)
        assert ability_context.ability_targets is not None

        with Session(engine) as session:
            session.add(
                GameCard(
                    game_session_id=fixture.game_session_id,
                    game_round_id=fixture.game_round_id,
                    value=5,
                    location="DiscardPile",
                    owner_game_player_id=None,
                    position=2,
                    face_up=True,
                )
            )
            session.commit()

        undo_outcome = undo_ability_discard(
            fixture,
            uuid.uuid4(),
            ability_context.ability_targets.decision_token,
        )
        assert undo_outcome.status == "Rejected"
        assert undo_outcome.reason == "ABILITY_UNDO_DISCARD_CHANGED"


def test_ability_window_expiry_completes_turn_without_leaking():
    with game_fixture(main_card_value=9) as fixture:
        assert discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Spy",
        ).status == "Accepted"

        with Session(engine) as session:
            game_turn_row = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_turn_id == game_turn_row.id,
                )
            ).scalar_one()

            game_turn_row.deadline_at = (
                datetime.now(timezone.utc) + timedelta(seconds=60)
            )
            ability.ability_deadline_at = (
                datetime.now(timezone.utc) - timedelta(seconds=1)
            )
            session.commit()

            game_turn_id = game_turn_row.id
            ability_id = ability.id

        timeout_result = expire(fixture)
        assert timeout_result.status == "Transitioned"

        with Session(engine) as session:
            expired_turn = session.get(GameTurn, game_turn_id)
            assert expired_turn is not None
            assert expired_turn.state == "Completed"
            assert expired_turn.ended_at is not None

            expired_ability = session.get(GameTurnAbility, ability_id)
            assert expired_ability is not None
            assert expired_ability.ended_at is not None
            assert expired_ability.confirmed_at is None

            active_turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalars().all()
            assert len(active_turns) == 1
            assert active_turns[0].state == "AwaitingAction"

        view = get_game_view(fixture, seat=1)
        assert view.active_ability is None


def test_peek_spy_deadline_is_capped_by_turn_deadline():
    with game_fixture(
        main_card_value=7,
        deadline_offset=timedelta(seconds=5),
    ) as fixture:
        assert discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Peek",
        ).status == "Accepted"

        with Session(engine) as session:
            game_turn_row = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_turn_id == game_turn_row.id,
                )
            ).scalar_one()

            assert (
                ability.ability_deadline_at
                == game_turn_row.deadline_at
            )
            assert (
                ability.ability_deadline_at
                <= datetime.now(timezone.utc) + timedelta(seconds=6)
            )


def test_ability_activation_replay_is_idempotent():
    with game_fixture(main_card_value=7) as fixture:
        request_id = uuid.uuid4()
        first_outcome = discard_with_ability(
            fixture,
            request_id,
            "Peek",
        )
        assert first_outcome.status == "Accepted"
        assert first_outcome.replayed is False

        replay_outcome = discard_with_ability(
            fixture,
            request_id,
            "Peek",
        )
        assert replay_outcome.status == "Accepted"
        assert replay_outcome.replayed is True

        conflict_outcome = discard_with_ability(
            fixture,
            request_id,
            "Swap",
        )
        assert conflict_outcome.status == "IdentityConflict"
        assert conflict_outcome.replayed is True

        with Session(engine) as session:
            ability_rows = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_session_id == fixture.game_session_id,
                )
            ).scalars().all()
            assert len(ability_rows) == 1


def test_end_ability_without_target_completes_turn():
    with game_fixture(main_card_value=9) as fixture:
        assert discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Spy",
        ).status == "Accepted"

        ability_context = get_decision_context(fixture)
        assert ability_context.ability_targets is not None

        end_outcome = end_ability(
            fixture,
            uuid.uuid4(),
            ability_context.ability_targets.decision_token,
        )
        assert end_outcome.status == "Accepted"

        with Session(engine) as session:
            completed_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.state == "Completed",
                )
            ).scalar_one()
            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_turn_id == completed_turn.id,
                )
            ).scalar_one()
            assert ability.confirmed_at is None
            assert ability.ended_at is not None

            active_turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalars().all()
            assert len(active_turns) == 1

        with pytest.raises(exceptions.GameTurnStateErrorException):
            get_ability_reveal(fixture, seat=fixture.acting_seat)


def test_call_cabo_enters_final_turns_and_exposes_caller():
    with game_fixture(
        seats=(0, 1, 2),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
    ) as fixture:
        non_actor = call_cabo(fixture, uuid.uuid4(), seat=1)
        assert non_actor.status == "Rejected"
        assert non_actor.reason == "REQUESTER_WRONG"

        request_id = uuid.uuid4()
        first = call_cabo(fixture, request_id)
        assert first.status == "Accepted"
        assert first.replayed is False

        replay = call_cabo(fixture, request_id)
        assert replay.status == "Accepted"
        assert replay.replayed is True

        repeated = call_cabo(fixture, uuid.uuid4())
        assert repeated.status == "Rejected"
        assert repeated.reason == "CABO_ALREADY_CALLED"

        during_final_turn = call_cabo(fixture, uuid.uuid4(), seat=1)
        assert during_final_turn.status == "Rejected"
        assert during_final_turn.reason == "CABO_ALREADY_CALLED"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"
            assert game_session.state_revision == 6

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "FinalTurns"
            assert (
                game_round.cabo_caller_game_player_id
                == fixture.player_by_seat[0]
            )

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[0].is_final_turn is False
            assert turns[1].state == "AwaitingAction"
            assert turns[1].is_final_turn is True
            assert turns[1].game_player_id == fixture.player_by_seat[1]

            viewer = session.get(
                UserAccount,
                fixture.account_by_seat[0],
            )
            assert viewer is not None
            view = game.get_game_view(
                session,
                viewer,
                fixture.game_session_id,
            )
            assert view.phase == "FinalTurns"
            assert (
                view.cabo_caller_account_id
                == fixture.account_by_seat[0]
            )
            assert view.final_turns_remaining_account_ids == [
                fixture.account_by_seat[1],
                fixture.account_by_seat[2],
            ]
            assert view.active_turn is not None
            assert (
                view.active_turn.acting_account_id
                == fixture.account_by_seat[1]
            )
            for player in view.players:
                for card in player.hand_cards:
                    assert card.face_up is False
                    assert "value" not in card.model_dump()

        for seat in (0, 1, 2):
            result = get_game_result(fixture, seat=seat)
            assert result.state == "Playing"
            assert result.latest_completed_round is None
            assert result.previous_rounds == []
            assert result.active_round_number == 1


def test_final_turns_progress_clockwise_then_settle_and_start_next_round():
    with game_fixture(
        seats=(0, 1, 2),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (2, 2, 2, 2),
            2: (3, 3, 3, 3),
        },
    ) as fixture:
        assert call_cabo(fixture, uuid.uuid4()).status == "Accepted"

        assert draw_from_drawpile(
            fixture,
            uuid.uuid4(),
            seat=1,
        ).status == "Accepted"
        assert discard(fixture, uuid.uuid4(), seat=1).status == "Accepted"

        with Session(engine) as session:
            active_turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalars().all()
            assert len(active_turns) == 1
            assert active_turns[0].is_final_turn is True
            assert active_turns[0].game_player_id == fixture.player_by_seat[2]

        view = get_game_view(fixture, seat=0)
        assert view.phase == "FinalTurns"
        assert view.final_turns_remaining_account_ids == [
            fixture.account_by_seat[2],
        ]

        assert draw_from_drawpile(
            fixture,
            uuid.uuid4(),
            seat=2,
        ).status == "Accepted"
        assert discard(fixture, uuid.uuid4(), seat=2).status == "Accepted"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Completed"
            assert game_round.ended_at is not None

            results = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                )
            ).scalars().all()
            assert len(results) == 3
            results_by_player = {
                result.game_player_id: result
                for result in results
            }
            caller_result = results_by_player[fixture.player_by_seat[0]]
            assert caller_result.is_cabo_caller is True
            assert caller_result.cabo_success is True
            assert caller_result.round_score == 0
            assert caller_result.game_total_after == 0
            assert results_by_player[
                fixture.player_by_seat[1]
            ].round_score == 8
            assert results_by_player[
                fixture.player_by_seat[2]
            ].round_score == 12
            assert all(
                result.is_kamikaze is False
                for result in results
            )

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert [turn.is_final_turn for turn in turns] == [
                False,
                True,
                True,
            ]

            next_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.round_number == 2,
                )
            ).scalar_one()
            assert next_round.state == "RoundIntermission"
            assert next_round.ready_deadline_at is not None
            assert (
                next_round.starting_game_player_id
                == fixture.player_by_seat[0]
            )

        result = get_game_result(fixture, seat=2)
        assert result.state == "Playing"
        assert result.active_round_number == 2
        assert result.latest_completed_round is not None
        assert result.latest_completed_round.round_number == 1
        assert result.latest_completed_round.cabo_caller_account_id == (
            fixture.account_by_seat[0]
        )
        assert len(result.latest_completed_round.players) == 3
        assert all(
            len(player.final_hand_cards) == 4
            for player in result.latest_completed_round.players
        )

        next_round_view = get_game_view(fixture, seat=1)
        assert next_round_view.phase == "RoundIntermission"
        assert next_round_view.ready_deadline_at is not None
        assert next_round_view.active_turn is None
        assert all(
            player.next_round_ready is False
            for player in next_round_view.players
        )

        after_settlement_cabo = call_cabo(fixture, uuid.uuid4())
        assert after_settlement_cabo.status == "Rejected"
        assert after_settlement_cabo.reason == "ROUND_INTERMISSION"

        assert start_next_round(fixture).status == "Transitioned"

        started_view = get_game_view(fixture, seat=1)
        assert started_view.phase == "InitialPeek"
        assert started_view.ready_deadline_at is None
        assert started_view.initial_peek_deadline_at is not None

        after_start_cabo = call_cabo(fixture, uuid.uuid4())
        assert after_start_cabo.status == "Rejected"
        assert after_start_cabo.reason == "CABO_NOT_ALLOWED"


def test_call_cabo_with_empty_draw_pile_settles_without_final_turns():
    with game_fixture(
        seats=(0, 1),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=0,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (2, 2, 2, 2),
        },
    ) as fixture:
        assert call_cabo(fixture, uuid.uuid4()).status == "Accepted"

        with Session(engine) as session:
            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Completed"

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalars().all()
            assert len(turns) == 1
            assert turns[0].is_final_turn is False
            assert turns[0].state == "Completed"

            results = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                )
            ).scalars().all()
            assert len(results) == 2

            next_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.round_number == 2,
                )
            ).scalar_one()
            assert next_round.state == "RoundIntermission"
            assert next_round.ready_deadline_at is not None


def test_final_turn_emptying_draw_pile_settles_before_remaining_players():
    with game_fixture(
        seats=(0, 1, 2),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=1,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (2, 2, 2, 2),
            2: (3, 3, 3, 3),
        },
    ) as fixture:
        assert call_cabo(fixture, uuid.uuid4()).status == "Accepted"

        assert draw_from_drawpile(
            fixture,
            uuid.uuid4(),
            seat=1,
        ).status == "Accepted"
        assert discard(fixture, uuid.uuid4(), seat=1).status == "Accepted"

        with Session(engine) as session:
            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Completed"

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert [turn.is_final_turn for turn in turns] == [False, True]
            assert turns[1].game_player_id == fixture.player_by_seat[1]

            results = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                )
            ).scalars().all()
            assert len(results) == 3
            results_by_player = {
                result.game_player_id: result
                for result in results
            }
            assert results_by_player[
                fixture.player_by_seat[0]
            ].cabo_success is True
            assert results_by_player[
                fixture.player_by_seat[2]
            ].round_score == 12

            next_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.round_number == 2,
                )
            ).scalar_one()
            assert next_round.state == "RoundIntermission"
            assert next_round.ready_deadline_at is not None


def test_cabo_failure_applies_penalty_and_tie_counts_as_success():
    with game_fixture(
        seats=(0, 1),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (10, 10, 10, 10),
            1: (1, 1, 1, 1),
        },
    ) as fixture:
        assert call_cabo(fixture, uuid.uuid4()).status == "Accepted"
        assert draw_from_drawpile(
            fixture,
            uuid.uuid4(),
            seat=1,
        ).status == "Accepted"
        assert discard(fixture, uuid.uuid4(), seat=1).status == "Accepted"

        with Session(engine) as session:
            results = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                )
            ).scalars().all()
            results_by_player = {
                result.game_player_id: result
                for result in results
            }
            caller_result = results_by_player[fixture.player_by_seat[0]]
            assert caller_result.hand_sum == 40
            assert caller_result.cabo_success is False
            assert caller_result.round_score == 50
            assert caller_result.game_total_after == 50
            assert results_by_player[
                fixture.player_by_seat[1]
            ].round_score == 4

            next_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.round_number == 2,
                )
            ).scalar_one()
            assert (
                next_round.starting_game_player_id
                == fixture.player_by_seat[1]
            )

    with game_fixture(
        seats=(0, 1),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (1, 1, 1, 1),
        },
    ) as fixture:
        assert call_cabo(fixture, uuid.uuid4()).status == "Accepted"
        assert draw_from_drawpile(
            fixture,
            uuid.uuid4(),
            seat=1,
        ).status == "Accepted"
        assert discard(fixture, uuid.uuid4(), seat=1).status == "Accepted"

        with Session(engine) as session:
            caller_result = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                    GameRoundResult.game_player_id == fixture.player_by_seat[0],
                )
            ).scalar_one()
            assert caller_result.hand_sum == 4
            assert caller_result.cabo_success is True
            assert caller_result.round_score == 0


def test_kamikaze_overrides_cabo_and_extra_penalties():
    with game_fixture(
        seats=(0, 1, 2),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (12, 12, 13, 13),
            2: (5, 5, 5, 5),
        },
    ) as fixture:
        assert call_cabo(fixture, uuid.uuid4()).status == "Accepted"

        assert draw_from_drawpile(
            fixture,
            uuid.uuid4(),
            seat=1,
        ).status == "Accepted"
        assert discard(fixture, uuid.uuid4(), seat=1).status == "Accepted"

        assert draw_from_drawpile(
            fixture,
            uuid.uuid4(),
            seat=2,
        ).status == "Accepted"
        assert discard(fixture, uuid.uuid4(), seat=2).status == "Accepted"

        with Session(engine) as session:
            results = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                )
            ).scalars().all()
            results_by_player = {
                result.game_player_id: result
                for result in results
            }
            caller_result = results_by_player[fixture.player_by_seat[0]]
            kamikaze_result = results_by_player[fixture.player_by_seat[1]]
            third_result = results_by_player[fixture.player_by_seat[2]]

            assert kamikaze_result.is_kamikaze is True
            assert kamikaze_result.cabo_success is None
            assert kamikaze_result.round_score == 0
            assert kamikaze_result.game_total_after == 0

            assert caller_result.cabo_success is None
            assert caller_result.round_score == 50
            assert caller_result.game_total_after == 50

            assert third_result.is_kamikaze is False
            assert third_result.round_score == 50
            assert third_result.game_total_after == 50

            next_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.round_number == 2,
                )
            ).scalar_one()
            assert (
                next_round.starting_game_player_id
                == fixture.player_by_seat[1]
            )


def _set_game_total(
    fixture: GameFixture,
    seat: int,
    game_total: int,
    score_reset_used: bool = False,
) -> None:
    with Session(engine) as session:
        player = session.get(GamePlayer, fixture.player_by_seat[seat])
        assert player is not None
        player.game_total = game_total
        player.score_reset_used = score_reset_used
        session.commit()


def _finish_cabo_round(
    fixture: GameFixture,
    final_turn_seats: tuple[int, ...],
) -> None:
    assert call_cabo(
        fixture,
        uuid.uuid4(),
    ).status == "Accepted"
    for final_turn_seat in final_turn_seats:
        assert draw_from_drawpile(
            fixture,
            uuid.uuid4(),
            seat=final_turn_seat,
        ).status == "Accepted"
        assert discard(
            fixture,
            uuid.uuid4(),
            seat=final_turn_seat,
        ).status == "Accepted"


def _add_room_members(
    fixture: GameFixture,
    ready_by_seat: dict[int, bool],
) -> uuid.UUID:
    with Session(engine) as session:
        room_id = session.execute(
            select(GameSession.room_id).where(
                GameSession.id == fixture.game_session_id
            )
        ).scalar_one()
        now = datetime.now(timezone.utc)
        session.add_all([
            RoomMember(
                room_id=room_id,
                account_id=fixture.account_by_seat[seat],
                seat_index=seat,
                is_ready=is_ready,
                joined_at=now,
            )
            for seat, is_ready in ready_by_seat.items()
        ])
        session.commit()
        return room_id


def test_round_score_reset_at_exactly_100_applies_once():
    with game_fixture(
        seats=(0, 1),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (2, 2, 3, 3),
        },
    ) as fixture:
        _set_game_total(fixture, 1, 90)
        _finish_cabo_round(fixture, (1,))

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"

            other_result = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                    GameRoundResult.game_player_id == fixture.player_by_seat[1],
                )
            ).scalar_one()
            assert other_result.round_score == 10
            assert other_result.reset_applied is True
            assert other_result.game_total_after == 50

            other_player = session.get(
                GamePlayer,
                fixture.player_by_seat[1],
            )
            assert other_player is not None
            assert other_player.game_total == 50
            assert other_player.score_reset_used is True

        result = get_game_result(fixture, seat=1)
        player_progress = next(
            player
            for player in result.players
            if player.account_id == fixture.account_by_seat[1]
        )
        assert player_progress.game_total == 50
        assert player_progress.score_reset_used is True


def test_score_reset_is_not_applied_twice():
    with game_fixture(
        seats=(0, 1),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (2, 2, 3, 3),
        },
    ) as fixture:
        _set_game_total(fixture, 1, 90, score_reset_used=True)
        _finish_cabo_round(fixture, (1,))

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"

            other_result = session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_round_id == fixture.game_round_id,
                    GameRoundResult.game_player_id == fixture.player_by_seat[1],
                )
            ).scalar_one()
            assert other_result.reset_applied is False
            assert other_result.game_total_after == 100

            other_player = session.get(
                GamePlayer,
                fixture.player_by_seat[1],
            )
            assert other_player is not None
            assert other_player.game_total == 100


def test_score_over_100_completes_game_and_result_view():
    with game_fixture(
        seats=(0, 1),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (2, 2, 3, 3),
        },
    ) as fixture:
        _set_game_total(fixture, 1, 91)
        _finish_cabo_round(fixture, (1,))

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Completed"
            assert game_session.ended_at is not None

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Completed"

            active_round_count = session.execute(
                select(func.count()).select_from(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.state.in_(
                        ("InitialReveal", "Playing", "FinalTurns", "Settling")
                    ),
                )
            ).scalar_one()
            assert active_round_count == 0

            caller_player = session.get(
                GamePlayer,
                fixture.player_by_seat[0],
            )
            other_player = session.get(
                GamePlayer,
                fixture.player_by_seat[1],
            )
            assert caller_player is not None
            assert other_player is not None
            assert caller_player.game_total == 0
            assert other_player.game_total == 101

        result = get_game_result(fixture, seat=0)
        assert result.state == "Completed"
        assert result.active_round_number is None
        assert result.winner_account_ids == [fixture.account_by_seat[0]]
        assert result.latest_completed_round is not None
        assert result.latest_completed_round.round_number == 1
        latest_cards_by_account = {
            player.account_id: player.final_hand_cards
            for player in result.latest_completed_round.players
        }
        assert len(latest_cards_by_account) == 2
        assert all(
            len(cards) == 4
            for cards in latest_cards_by_account.values()
        )

        ended_cabo = call_cabo(fixture, uuid.uuid4())
        assert ended_cabo.status == "Rejected"
        assert ended_cabo.reason == "GAME_ENDED"


def test_game_completion_returns_room_to_lobby_and_resets_non_host_ready():
    with game_fixture(
        seats=(0, 1),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (2, 2, 3, 3),
        },
    ) as fixture:
        room_id = _add_room_members(fixture, {0: True, 1: True})
        _set_game_total(fixture, 1, 91)
        _finish_cabo_round(fixture, (1,))

        with Session(engine) as session:
            room = session.get(Room, room_id)
            assert room is not None
            assert room.state == "Lobby"

            members_by_seat = {
                member.seat_index: member
                for member in session.execute(
                    select(RoomMember).where(
                        RoomMember.room_id == room_id,
                        RoomMember.left_at.is_(None),
                    )
                ).scalars().all()
            }
            assert members_by_seat[0].is_ready is True
            assert members_by_seat[1].is_ready is False

            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Completed"

            host_user = session.get(
                UserAccount,
                fixture.account_by_seat[0],
            )
            assert host_user is not None
            current_room = room_service.get_current_room(
                session,
                host_user,
            )
            assert current_room is not None
            assert current_room.id == room_id
            assert current_room.state == "Lobby"
            assert current_room.game_session_id is None
            assert {
                member.seat_index: member.is_ready
                for member in current_room.members
            } == {0: True, 1: False}

            with pytest.raises(exceptions.GameMembersNotReadyException):
                game.validate_start_game(session, host_user, room_id)


def test_next_round_keeps_room_in_playing_state():
    with game_fixture(
        seats=(0, 1),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (2, 2, 3, 3),
        },
    ) as fixture:
        room_id = _add_room_members(fixture, {0: True, 1: True})
        _finish_cabo_round(fixture, (1,))

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"

            room = session.get(Room, room_id)
            assert room is not None
            assert room.state == "Playing"

            members = session.execute(
                select(RoomMember).where(
                    RoomMember.room_id == room_id,
                    RoomMember.left_at.is_(None),
                )
            ).scalars().all()
            assert len(members) == 2
            assert all(member.is_ready for member in members)


def test_game_result_keeps_full_detail_for_latest_round_only():
    with game_fixture(
        seats=(0, 1),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (2, 2, 3, 3),
        },
    ) as fixture:
        now = datetime.now(timezone.utc)
        with Session(engine) as session:
            current_round = session.get(GameRound, fixture.game_round_id)
            assert current_round is not None
            current_round.round_number = 2
            current_round.starting_game_player_id = (
                fixture.player_by_seat[0]
            )

            historical_round = GameRound(
                game_session_id=fixture.game_session_id,
                round_number=1,
                state="Completed",
                starting_game_player_id=fixture.player_by_seat[0],
                cabo_caller_game_player_id=fixture.player_by_seat[0],
                started_at=now - timedelta(minutes=5),
                ended_at=now - timedelta(minutes=4),
            )
            session.add(historical_round)
            session.flush()

            for seat, (hand_sum, round_score, total_after) in {
                0: (10, 10, 10),
                1: (6, 6, 6),
            }.items():
                session.add(
                    GameRoundResult(
                        game_session_id=fixture.game_session_id,
                        game_round_id=historical_round.id,
                        game_player_id=fixture.player_by_seat[seat],
                        hand_sum=hand_sum,
                        round_score=round_score,
                        extra_penalty_points=0,
                        is_cabo_caller=(seat == 0),
                        cabo_success=(False if seat == 0 else None),
                        is_kamikaze=False,
                        game_total_after=total_after,
                        reset_applied=False,
                        final_hand_values=[
                            {"position": 0, "value": 4},
                            {"position": 1, "value": 5},
                            {"position": 2, "value": 1},
                            {"position": 3, "value": 0},
                        ],
                    )
                )
            session.commit()

        _finish_cabo_round(fixture, (1,))

        result = get_game_result(fixture, seat=1)
        assert result.state == "Playing"
        assert result.active_round_number == 3
        assert result.latest_completed_round is not None
        assert result.latest_completed_round.round_number == 2
        assert all(
            len(player.final_hand_cards) == 4
            for player in result.latest_completed_round.players
        )

        assert len(result.previous_rounds) == 1
        previous_round = result.previous_rounds[0]
        assert previous_round.round_number == 1
        assert previous_round.cabo_caller_account_id == (
            fixture.account_by_seat[0]
        )
        assert {
            player.seat_index: player.round_score
            for player in previous_round.players
        } == {0: 10, 1: 6}
        for player in previous_round.players:
            assert set(player.model_dump()) == {
                "account_id",
                "seat_index",
                "round_score",
            }


def test_find_expired_turn_ids_matches_only_due_turns():
    with game_fixture(deadline_offset=timedelta(seconds=-1)) as expired, \
            game_fixture(deadline_offset=timedelta(seconds=60)) as live:
        with Session(engine) as session:
            expired_ids = game_timeout_worker.find_expired_game_turn_ids(
                session,
                10,
                [],
            )
            assert expired.game_session_id in expired_ids
            assert live.game_session_id not in expired_ids


def test_find_expired_turn_ids_matches_expired_ability_window():
    with game_fixture(main_card_value=9) as fixture:
        outcome = discard_with_ability(
            fixture,
            uuid.uuid4(),
            "Spy",
        )
        assert outcome.status == "Accepted"

        with Session(engine) as session:
            game_turn_row = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_turn_id == game_turn_row.id,
                    GameTurnAbility.ended_at.is_(None),
                )
            ).scalar_one()
            assert ability.ability_deadline_at <= game_turn_row.deadline_at

            game_turn_row.deadline_at = (
                datetime.now(timezone.utc) + timedelta(seconds=60)
            )
            ability.ability_deadline_at = (
                datetime.now(timezone.utc) - timedelta(seconds=1)
            )
            session.commit()

        with Session(engine) as session:
            expired_ids = game_timeout_worker.find_expired_game_turn_ids(
                session,
                10,
                [],
            )
            assert fixture.game_session_id in expired_ids


def test_find_expired_turn_ids_includes_final_turns():
    with game_fixture(deadline_offset=timedelta(seconds=-1)) as fixture:
        with Session(engine) as session:
            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            game_round.state = "FinalTurns"
            game_round.cabo_caller_game_player_id = (
                fixture.player_by_seat[fixture.acting_seat]
            )
            session.commit()

        with Session(engine) as session:
            expired_ids = game_timeout_worker.find_expired_game_turn_ids(
                session,
                10,
                [],
            )
            assert fixture.game_session_id in expired_ids


def test_find_expired_turn_ids_excludes_completed_turn():
    with game_fixture(deadline_offset=timedelta(seconds=-1)) as fixture:
        with Session(engine) as session:
            game_turn_row = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            game_turn_row.state = "Completed"
            game_turn_row.ended_at = datetime.now(timezone.utc)
            session.commit()

        with Session(engine) as session:
            expired_ids = game_timeout_worker.find_expired_game_turn_ids(
                session,
                10,
                [],
            )
            assert fixture.game_session_id not in expired_ids


def test_find_expired_turn_ids_excludes_completed_game():
    with game_fixture(deadline_offset=timedelta(seconds=-1)) as fixture:
        with Session(engine) as session:
            game_session = session.get(GameSession, fixture.game_session_id)
            assert game_session is not None
            game_session.state = "Completed"
            session.commit()

        with Session(engine) as session:
            expired_ids = game_timeout_worker.find_expired_game_turn_ids(
                session,
                10,
                [],
            )
            assert fixture.game_session_id not in expired_ids


def test_process_game_turn_timeout_transitions_due_turn(monkeypatch):
    monkeypatch.setattr(game_timeout_worker, "engine", engine)
    monkeypatch.setattr(game_timeout_worker, "retry_after_by_game_ids", {})

    with game_fixture(deadline_offset=timedelta(seconds=-1)) as fixture:
        transitioned_ids = game_timeout_worker.process_game_turn_timeout()

        assert fixture.game_session_id in transitioned_ids

        with Session(engine) as session:
            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[1].state == "AwaitingAction"
            assert turns[1].game_player_id == fixture.player_by_seat[1]
