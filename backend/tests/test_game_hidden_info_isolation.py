from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.exc import exceptions
from app.models import (GameCard, GameCommandRequest, GamePlayer, GameRound,
                        GameRoundResult, GameSession, GameTurn, GameTurnAbility,
                        Room, RoomMember, UserAccount)
from app.services import game, game_command
from app.services import room as room_service

from test_game_round import started_game
from test_game_turn_orchestrator import (_add_room_members,
                                         _finish_cabo_round,
                                         confirm_ability_target,
                                         discard_with_ability,
                                         draw_from_drawpile, end_ability,
                                         engine, game_fixture,
                                         get_decision_context,
                                         get_current_action_private_view,
                                         hand_cards_by_position,
                                         start_next_round)


def _seat_account_id(fixture, seat: int) -> uuid.UUID:
    if hasattr(fixture, "account_by_seat"):
        return fixture.account_by_seat[seat]
    return fixture.account_ids[seat]


def _as(fixture, seat: int, service):
    with Session(engine) as session:
        user = session.get(UserAccount, _seat_account_id(fixture, seat))
        assert user is not None
        return service(session, user, fixture.game_session_id)


def _view(fixture, seat: int):
    return _as(fixture, seat, game.get_game_view)


def _result(fixture, seat: int):
    return _as(fixture, seat, game.get_game_result)


def _initial_peek_view(fixture, seat: int):
    return _as(fixture, seat, game.get_initial_peek_view)


def _reveal(fixture, seat: int):
    return _as(fixture, seat, game.get_ability_reveal)


def _active_round(session: Session, game_session_id: uuid.UUID) -> GameRound:
    return session.execute(
        select(GameRound).where(
            GameRound.game_session_id == game_session_id,
            GameRound.state.in_(
                ("RoundIntermission", "InitialReveal", "Playing",
                 "FinalTurns", "Settling")
            ),
        )
    ).scalar_one()


def _assert_no_serialized_values(payload_json: str) -> None:
    assert '"value":' not in payload_json


def _assert_all_hands_face_down(view) -> None:
    for player in view.players:
        for card in player.hand_cards:
            assert card.face_up is False
            assert "value" not in card.model_dump()


def test_game_view_hides_hidden_values_across_turn_phases():
    with game_fixture(
        seats=(0, 1),
        acting_seat=0,
        main_card_value=7,
        hand_values_by_seat={
            0: (10, 12, 13, 10),
            1: (8, 9, 13, 8),
        },
    ) as fixture:
        for seat in (0, 1):
            view = _view(fixture, seat)
            assert view.phase == "PlayerTurn"
            assert view.draw_pile.card_count == 10
            assert view.discard_pile.top_card_value == 3
            assert view.active_ability is None
            _assert_no_serialized_values(view.model_dump_json())
            _assert_all_hands_face_down(view)

        private_view = get_current_action_private_view(fixture)
        assert private_view.value == 7
        with pytest.raises(exceptions.RequesterWrongException):
            _as(fixture, 1, game.get_current_action_private_view)

        context = get_decision_context(fixture)
        assert "value" not in context.main_card.model_dump()
        with pytest.raises(exceptions.RequesterWrongException):
            _as(fixture, 1, game.get_decision_context)

        assert discard_with_ability(
            fixture, uuid.uuid4(), "Peek"
        ).status == "Accepted"

        unconfirmed_other = _view(fixture, 1)
        assert unconfirmed_other.active_ability is None
        assert unconfirmed_other.discard_pile.top_card_value == 7
        _assert_no_serialized_values(unconfirmed_other.model_dump_json())
        _assert_all_hands_face_down(unconfirmed_other)

        ability_context = get_decision_context(fixture)
        decision_token = ability_context.ability_targets.decision_token
        assert confirm_ability_target(
            fixture,
            uuid.uuid4(),
            decision_token,
            {"kind": "PeekTarget", "position": 1},
        ).status == "Accepted"

        confirmed_other = _view(fixture, 1)
        assert confirmed_other.active_ability is not None
        assert confirmed_other.active_ability.ability_type == "Peek"
        assert confirmed_other.active_ability.target_position == 1
        _assert_no_serialized_values(confirmed_other.model_dump_json())
        _assert_all_hands_face_down(confirmed_other)

        assert get_decision_context(fixture).decision_type == (
            "ObserveAbilityReveal"
        )
        assert "value" not in (
            get_decision_context(fixture).ability_reveal.model_dump()
        )

        reveal = _reveal(fixture, 0)
        assert reveal.value == 12
        with pytest.raises(exceptions.RequesterWrongException):
            _reveal(fixture, 1)

        assert end_ability(
            fixture, uuid.uuid4(), decision_token
        ).status == "Accepted"

        next_turn_view = _view(fixture, 1)
        assert next_turn_view.active_turn is not None
        assert next_turn_view.active_ability is None
        _assert_no_serialized_values(next_turn_view.model_dump_json())
        _assert_all_hands_face_down(next_turn_view)

        peeked_card = hand_cards_by_position(fixture, seat=0)[1]
        assert peeked_card.face_up is False


def test_initial_reveal_progress_public_values_private():
    with started_game(seats=(0, 1, 2)) as fixture:
        with Session(engine) as session:
            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            deadline = game_round.initial_peek_deadline_at
            assert deadline is not None
            seat_one_user = session.get(
                UserAccount,
                _seat_account_id(fixture, 1),
            )
            assert seat_one_user is not None
            peek = game.apply_initial_peek(
                session,
                seat_one_user,
                fixture.game_session_id,
                2,
            )
            session.commit()

        assert peek.remaining_peek_count == 1
        assert peek.deadline_at == deadline

        with Session(engine) as session:
            peeked_card = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == (
                        fixture.player_ids_by_seat[1]
                    ),
                    GameCard.location == "Hand",
                    GameCard.position == 2,
                )
            ).scalar_one()
            secret_value = peeked_card.value
            assert peeked_card.face_up is False

        view = _view(fixture, 0)
        assert view.phase == "InitialPeek"
        assert view.active_turn is None
        _assert_no_serialized_values(view.model_dump_json())
        _assert_all_hands_face_down(view)
        progress_by_seat = {
            player.seat_index: (
                player.initial_peek_completed,
                player.initial_peek_confirmed_positions,
            )
            for player in view.players
        }
        assert progress_by_seat == {
            0: (False, []),
            1: (False, [2]),
            2: (False, []),
        }

        seat_one_progress = _initial_peek_view(fixture, 1)
        assert seat_one_progress.account_id == _seat_account_id(fixture, 1)
        assert [
            card.model_dump()
            for card in seat_one_progress.revealed_cards
        ] == [{"position": 2, "value": secret_value}]
        assert seat_one_progress.remaining_peek_count == 1
        assert seat_one_progress.deadline_at == deadline

        for seat in (0, 2):
            other_progress = _initial_peek_view(fixture, seat)
            assert other_progress.revealed_cards == []
            assert other_progress.remaining_peek_count == 2

        with Session(engine) as session:
            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            game_round.initial_peek_deadline_at = (
                datetime.now(timezone.utc) - timedelta(seconds=1)
            )
            session.commit()

        with pytest.raises(exceptions.InitialPeekExpiredException):
            _initial_peek_view(fixture, 1)

        with Session(engine) as session:
            seat_zero_user = session.get(
                UserAccount,
                _seat_account_id(fixture, 0),
            )
            assert seat_zero_user is not None
            with pytest.raises(exceptions.InitialPeekExpiredException):
                game.apply_initial_peek(
                    session,
                    seat_zero_user,
                    fixture.game_session_id,
                    0,
                )
            session.rollback()

        expired_view = _view(fixture, 0)
        assert expired_view.phase == "InitialPeek"
        _assert_no_serialized_values(expired_view.model_dump_json())
        _assert_all_hands_face_down(expired_view)


def test_ability_reveal_stable_then_expires():
    with game_fixture(
        main_card_value=7,
        hand_values_by_seat={
            0: (10, 12, 13, 10),
            1: (8, 9, 13, 8),
        },
    ) as fixture:
        assert discard_with_ability(
            fixture, uuid.uuid4(), "Peek"
        ).status == "Accepted"
        ability_context = get_decision_context(fixture)
        decision_token = ability_context.ability_targets.decision_token
        assert confirm_ability_target(
            fixture,
            uuid.uuid4(),
            decision_token,
            {"kind": "PeekTarget", "position": 1},
        ).status == "Accepted"

        first_reveal = _reveal(fixture, 0)
        second_reveal = _reveal(fixture, 0)
        assert first_reveal.value == 12
        assert second_reveal.value == first_reveal.value
        assert (
            second_reveal.reveal_deadline_at
            == first_reveal.reveal_deadline_at
        )

        other_view = _view(fixture, 1)
        assert other_view.active_ability is not None
        _assert_no_serialized_values(other_view.model_dump_json())

        with Session(engine) as session:
            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_session_id == (
                        fixture.game_session_id
                    ),
                    GameTurnAbility.ended_at.is_(None),
                )
            ).scalar_one()
            ability.ability_deadline_at = (
                datetime.now(timezone.utc) - timedelta(seconds=1)
            )
            session.commit()

        with pytest.raises(exceptions.AbilityWindowExpiredException):
            _reveal(fixture, 0)

        end_outcome = end_ability(
            fixture,
            uuid.uuid4(),
            decision_token,
        )
        assert end_outcome.status == "Rejected"
        assert end_outcome.reason == "ABILITY_WINDOW_EXPIRED"

        expired_view = _view(fixture, 1)
        assert expired_view.active_ability is not None
        _assert_no_serialized_values(expired_view.model_dump_json())


def test_current_action_private_view_expires_with_turn():
    with game_fixture(main_card_value=11) as fixture:
        assert get_current_action_private_view(fixture).value == 11

        with Session(engine) as session:
            game_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            game_turn.started_at = (
                datetime.now(timezone.utc) - timedelta(seconds=91)
            )
            game_turn.deadline_at = (
                datetime.now(timezone.utc) - timedelta(seconds=1)
            )
            session.commit()

        with pytest.raises(exceptions.GameTurnTimeoutException):
            get_current_action_private_view(fixture)

        with pytest.raises(exceptions.GameTurnTimeoutException):
            get_decision_context(fixture)

        expired_view = _view(fixture, 0)
        assert expired_view.active_turn is not None
        _assert_no_serialized_values(expired_view.model_dump_json())
        _assert_all_hands_face_down(expired_view)


def test_kick_during_reveal_aborts_without_leaking():
    with game_fixture(
        seats=(0, 1),
        main_card_value=7,
        hand_values_by_seat={
            0: (10, 12, 13, 10),
            1: (8, 9, 13, 8),
        },
    ) as fixture:
        room_id = _add_room_members(fixture, {0: True, 1: True})
        assert discard_with_ability(
            fixture, uuid.uuid4(), "Peek"
        ).status == "Accepted"
        ability_context = get_decision_context(fixture)
        assert confirm_ability_target(
            fixture,
            uuid.uuid4(),
            ability_context.ability_targets.decision_token,
            {"kind": "PeekTarget", "position": 1},
        ).status == "Accepted"

        with Session(engine) as session:
            host_user = session.get(
                UserAccount,
                fixture.account_by_seat[0],
            )
            assert host_user is not None
            aborted_game_session_id = room_service.kick_room_member(
                session,
                host_user,
                room_id,
                fixture.account_by_seat[1],
            )
        assert aborted_game_session_id == fixture.game_session_id

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Aborted"
            assert game_session.ended_at is not None

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Aborted"
            assert game_round.ended_at is not None

            game_turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert game_turn.state == "Aborted"
            assert game_turn.ended_at is not None

            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_session_id == (
                        fixture.game_session_id
                    ),
                )
            ).scalar_one()
            assert ability.ended_at is not None

            assert session.execute(
                select(GameRoundResult).where(
                    GameRoundResult.game_session_id == (
                        fixture.game_session_id
                    ),
                )
            ).scalars().all() == []

            room = session.get(Room, room_id)
            assert room is not None
            assert room.state == "Lobby"
            assert room.host_account_id == fixture.account_by_seat[0]

            members_by_seat = {
                member.seat_index: member
                for member in session.execute(
                    select(RoomMember).where(
                        RoomMember.room_id == room_id,
                    )
                ).scalars().all()
            }
            assert members_by_seat[1].left_at is not None
            assert members_by_seat[0].left_at is None
            assert members_by_seat[0].is_ready is True

            peeked_card = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.owner_game_player_id == (
                        fixture.player_by_seat[0]
                    ),
                    GameCard.location == "Hand",
                    GameCard.position == 1,
                )
            ).scalar_one()
            assert peeked_card.face_up is False
            assert peeked_card.value == 12

        for seat in (0, 1):
            with pytest.raises(exceptions.GameAlreadyEndedException):
                _view(fixture, seat)
            with pytest.raises(exceptions.GameAlreadyEndedException):
                _initial_peek_view(fixture, seat)

        with pytest.raises(exceptions.GameAlreadyEndedException):
            _reveal(fixture, 0)

        for seat in (0, 1):
            result = _result(fixture, seat)
            assert result.state == "Aborted"
            assert result.latest_completed_round is None
            assert result.previous_rounds == []
            assert result.winner_account_ids == []
            _assert_no_serialized_values(result.model_dump_json())

        with Session(engine) as session:
            assert not game.verify_game_subscription_permission(
                session,
                fixture.account_by_seat[0],
                fixture.game_session_id,
            )
            assert not game.verify_game_subscription_permission(
                session,
                fixture.account_by_seat[1],
                fixture.game_session_id,
            )

            host_user = session.get(
                UserAccount,
                fixture.account_by_seat[0],
            )
            assert host_user is not None
            room_view = room_service.get_room_info(
                session,
                host_user,
                room_id,
            )
            assert room_view.state == "Lobby"
            assert room_view.game_session_id is None
            assert [
                member.account_id
                for member in room_view.members
            ] == [fixture.account_by_seat[0]]

            kicked_user = session.get(
                UserAccount,
                fixture.account_by_seat[1],
            )
            assert kicked_user is not None
            with pytest.raises(exceptions.RequesterWrongException):
                room_service.get_room_info(
                    session,
                    kicked_user,
                    room_id,
                )


def test_next_round_result_scope_keeps_new_cards_hidden():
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
        _finish_cabo_round(fixture, (1,))

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"

            active_round = _active_round(
                session,
                fixture.game_session_id,
            )
            assert active_round.id != fixture.game_round_id
            assert active_round.round_number == 2
            assert active_round.state == "RoundIntermission"
            assert active_round.ready_deadline_at is not None

            new_round_card_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == active_round.id,
                )
            ).scalar_one()
            assert new_round_card_count == 0

        intermission_view = _view(fixture, 0)
        assert intermission_view.phase == "RoundIntermission"
        assert intermission_view.ready_deadline_at is not None
        assert intermission_view.active_turn is None
        _assert_no_serialized_values(intermission_view.model_dump_json())
        assert all(
            player.hand_cards == []
            for player in intermission_view.players
        )
        assert all(
            player.next_round_ready is False
            for player in intermission_view.players
        )

        assert start_next_round(fixture).status == "Transitioned"

        view = _view(fixture, 0)
        assert view.phase == "InitialPeek"
        _assert_no_serialized_values(view.model_dump_json())
        _assert_all_hands_face_down(view)
        assert all(
            player.initial_peek_completed is False
            for player in view.players
        )

        result = _result(fixture, 0)
        assert result.state == "Playing"
        assert result.active_round_number == 2
        assert result.latest_completed_round is not None
        assert result.latest_completed_round.round_number == 1
        assert result.previous_rounds == []
        assert result.winner_account_ids == []
        assert {
            player.account_id: [
                card.value
                for card in player.final_hand_cards
            ]
            for player in result.latest_completed_round.players
        } == {
            fixture.account_by_seat[0]: [1, 1, 1, 1],
            fixture.account_by_seat[1]: [2, 2, 3, 3],
        }


def test_command_replay_never_reserves_private_value():
    with game_fixture(turn_state="AwaitingAction") as fixture:
        draw_request_id = uuid.uuid4()
        fresh_draw = draw_from_drawpile(fixture, draw_request_id)
        assert fresh_draw.status == "Accepted"
        assert fresh_draw.replayed is False
        assert fresh_draw.draw_pile_result is not None
        assert fresh_draw.draw_pile_result.value == 4

        replayed_draw = draw_from_drawpile(fixture, draw_request_id)
        assert replayed_draw.status == "Accepted"
        assert replayed_draw.replayed is True
        assert replayed_draw.draw_pile_result is None

        other_account_draw = draw_from_drawpile(
            fixture,
            draw_request_id,
            seat=1,
        )
        assert other_account_draw.status == "Rejected"
        assert other_account_draw.reason in (
            "REQUESTER_WRONG",
            "GAMETURN_STATE_ERROR",
        )
        assert other_account_draw.draw_pile_result is None

        with Session(engine) as session:
            request_rows = session.execute(
                select(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == (
                        fixture.game_session_id
                    ),
                    GameCommandRequest.request_id == draw_request_id,
                )
            ).scalars().all()
            assert len(request_rows) == 2
            accepted_row = next(
                row
                for row in request_rows
                if row.status == "Accepted"
            )
            rejected_row = next(
                row
                for row in request_rows
                if row.status == "Rejected"
            )
            assert accepted_row.account_id == fixture.account_by_seat[0]
            assert accepted_row.result_payload == {}
            assert rejected_row.account_id == fixture.account_by_seat[1]
            assert "value" not in rejected_row.result_payload

    with started_game(seats=(0, 1)) as fixture:
        peek_request_id = uuid.uuid4()

        def run_initial_peek(seat: int, position: int):
            with Session(engine) as session:
                user = session.get(
                    UserAccount,
                    _seat_account_id(fixture, seat),
                )
                assert user is not None
                return game_command.initial_peek_command(
                    session,
                    fixture.game_session_id,
                    user,
                    peek_request_id,
                    position,
                )

        with Session(engine) as session:
            first_card = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == (
                        fixture.player_ids_by_seat[0]
                    ),
                    GameCard.location == "Hand",
                    GameCard.position == 0,
                )
            ).scalar_one()
            first_secret_value = first_card.value

        fresh_peek = run_initial_peek(0, 0)
        assert fresh_peek.status == "Accepted"
        assert fresh_peek.replayed is False
        assert fresh_peek.peek_result is not None
        assert fresh_peek.peek_result.value == first_secret_value

        replayed_peek = run_initial_peek(0, 0)
        assert replayed_peek.status == "Accepted"
        assert replayed_peek.replayed is True
        assert replayed_peek.peek_result is None

        with Session(engine) as session:
            second_card = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == (
                        fixture.player_ids_by_seat[1]
                    ),
                    GameCard.location == "Hand",
                    GameCard.position == 1,
                )
            ).scalar_one()
            second_secret_value = second_card.value

        other_account_peek = run_initial_peek(1, 1)
        assert other_account_peek.status == "Accepted"
        assert other_account_peek.replayed is False
        assert other_account_peek.peek_result is not None
        assert other_account_peek.peek_result.value == second_secret_value

        with Session(engine) as session:
            request_rows = session.execute(
                select(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == (
                        fixture.game_session_id
                    ),
                    GameCommandRequest.request_id == peek_request_id,
                )
            ).scalars().all()
            assert {
                row.account_id: row.status
                for row in request_rows
            } == {
                _seat_account_id(fixture, 0): "Accepted",
                _seat_account_id(fixture, 1): "Accepted",
            }
            assert all(
                "value" not in row.result_payload
                for row in request_rows
            )


def test_non_participant_cannot_read_private_endpoints():
    with game_fixture() as fixture:
        suffix = uuid.uuid4().hex
        with Session(engine) as session:
            spectator = UserAccount(
                username=f"spec_{suffix[:8]}",
                normalized_username=f"spec_{suffix}",
                email=f"spec_{suffix}@test.local",
                normalized_email=f"spec_{suffix}@test.local",
                hashed_password="test-only",
            )
            session.add(spectator)
            session.flush()
            spectator_id = spectator.id
            room_id = session.execute(
                select(GameSession.room_id).where(
                    GameSession.id == fixture.game_session_id,
                )
            ).scalar_one()
            session.commit()

        try:
            private_endpoints = (
                game.get_game_view,
                game.get_game_result,
                game.get_initial_peek_view,
                game.get_current_action_private_view,
                game.get_decision_context,
                game.get_ability_reveal,
            )
            for endpoint in private_endpoints:
                with Session(engine) as session:
                    user = session.get(UserAccount, spectator_id)
                    assert user is not None
                    with pytest.raises(
                        exceptions.GameNotAccessibleException
                    ):
                        endpoint(
                            session,
                            user,
                            fixture.game_session_id,
                        )

            with Session(engine) as session:
                assert not game.verify_game_subscription_permission(
                    session,
                    spectator_id,
                    fixture.game_session_id,
                )
                assert not room_service.verify_room_subscription_permission(
                    session,
                    spectator_id,
                    room_id,
                )
                user = session.get(UserAccount, spectator_id)
                assert user is not None
                with pytest.raises(exceptions.RequesterWrongException):
                    room_service.get_room_info(
                        session,
                        user,
                        room_id,
                    )
        finally:
            with Session(engine) as session:
                session.execute(
                    delete(UserAccount).where(
                        UserAccount.id == spectator_id,
                    )
                )
                session.commit()
