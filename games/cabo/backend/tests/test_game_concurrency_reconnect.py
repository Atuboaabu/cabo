import asyncio
import contextlib
import threading
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.exc import exceptions
from app.models import (GameCard, GameCommandRequest, GameRound,
                        GameRoundResult, GameSession, GameTurn, GameTurnAbility,
                        Room, RoomMember, UserAccount)
from app.services import game, room as room_service
from app.websocket.manager import game_manager

from test_game_turn_orchestrator import (_add_room_members, _set_game_total,
                                         call_cabo, confirm_ability_target,
                                         discard, discard_with_ability,
                                         draw_from_drawpile, engine,
                                         get_current_action_private_view,
                                         get_decision_context, get_game_view,
                                         game_fixture, replace)


class _DeadlockOrigin:
    sqlstate = "40P01"


class _SerializationFailureOrigin:
    sqlstate = "40001"


def _fake_sessions():
    token = object()

    def factory():
        return contextlib.nullcontext(token)

    return token, factory


def test_room_management_retry_recovers_from_single_deadlock():
    token, session_factory = _fake_sessions()
    calls = []

    def operation(session):
        calls.append(session)
        if len(calls) == 1:
            raise OperationalError("stmt", {}, _DeadlockOrigin())
        return "done"

    result = room_service.run_room_management_with_retry(
        operation,
        session_factory=session_factory,
    )
    assert result == "done"
    assert calls == [token, token]


def test_room_management_retry_gives_clean_conflict_after_repeated_deadlock():
    _, session_factory = _fake_sessions()

    def operation(session):
        raise OperationalError("stmt", {}, _DeadlockOrigin())

    with pytest.raises(exceptions.RoomOperationConflictException):
        room_service.run_room_management_with_retry(
            operation,
            session_factory=session_factory,
        )


def test_room_management_retry_propagates_non_deadlock_errors():
    _, session_factory = _fake_sessions()
    attempts = []

    def operation(session):
        attempts.append(1)
        raise OperationalError("stmt", {}, _SerializationFailureOrigin())

    with pytest.raises(OperationalError):
        room_service.run_room_management_with_retry(
            operation,
            session_factory=session_factory,
        )
    assert len(attempts) == 1


def test_pending_duplicate_request_returns_not_yet_determined():
    with game_fixture() as fixture:
        request_id = uuid.uuid4()
        with Session(engine) as session:
            session.add(
                GameCommandRequest(
                    game_session_id=fixture.game_session_id,
                    account_id=fixture.account_by_seat[fixture.acting_seat],
                    request_id=request_id,
                    command_type="SingleCardReplace",
                    status="Pending",
                    request_payload={"position": 0},
                )
            )
            session.commit()

        outcome = replace(fixture, request_id, position=0)
        assert outcome.status == "NotYetDetermined"
        assert outcome.replayed is True

        with Session(engine) as session:
            request = session.execute(
                select(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == fixture.game_session_id,
                    GameCommandRequest.request_id == request_id,
                )
            ).scalar_one()
            assert request.status == "Pending"
            assert request.decided_at is None

            game_session = session.get(GameSession, fixture.game_session_id)
            assert game_session is not None
            assert game_session.state_revision == 5

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalars().all()
            assert len(turns) == 1
            assert turns[0].ended_at is None

        assert get_current_action_private_view(fixture).value == 11


def test_rejected_command_replay_returns_same_reason():
    with game_fixture() as fixture:
        request_id = uuid.uuid4()

        first = replace(fixture, request_id, position=99)
        second = replace(fixture, request_id, position=99)
        assert first.status == "Rejected"
        assert first.replayed is False
        assert first.reason == "INVALID_REPLACE_TARGET"
        assert second.status == "Rejected"
        assert second.replayed is True
        assert second.reason == first.reason

        conflicting = replace(fixture, request_id, position=0)
        assert conflicting.status == "IdentityConflict"
        assert conflicting.replayed is True

        with Session(engine) as session:
            request = session.execute(
                select(GameCommandRequest).where(
                    GameCommandRequest.game_session_id == fixture.game_session_id,
                    GameCommandRequest.request_id == request_id,
                )
            ).scalar_one()
            assert request.status == "Rejected"
            assert request.result_payload == {"reason": "INVALID_REPLACE_TARGET"}

            game_session = session.get(GameSession, fixture.game_session_id)
            assert game_session is not None
            assert game_session.state_revision == 5

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalars().all()
            assert len(turns) == 1
            assert turns[0].state == "AwaitingCardDecision"


def _domain_snapshot(
    game_session_id: uuid.UUID,
    room_id: uuid.UUID,
) -> dict:
    with Session(engine) as session:
        game_session = session.get(GameSession, game_session_id)
        assert game_session is not None
        game_round = session.execute(
            select(GameRound).where(
                GameRound.game_session_id == game_session_id,
            )
        ).scalar_one()
        turns = session.execute(
            select(GameTurn).where(
                GameTurn.game_session_id == game_session_id,
            ).order_by(GameTurn.turn_number)
        ).scalars().all()
        command_count = session.execute(
            select(func.count()).select_from(GameCommandRequest).where(
                GameCommandRequest.game_session_id == game_session_id,
            )
        ).scalar_one()
        room = session.get(Room, room_id)
        assert room is not None
        members = session.execute(
            select(RoomMember).where(
                RoomMember.room_id == room_id,
            ).order_by(RoomMember.seat_index)
        ).scalars().all()

        return {
            "game_state": (
                game_session.state,
                game_session.state_revision,
                game_session.ended_at,
            ),
            "round_state": (
                game_round.state,
                game_round.initial_peek_deadline_at,
                game_round.ended_at,
            ),
            "turns": [
                (
                    turn.id,
                    turn.turn_number,
                    turn.state,
                    turn.deadline_at,
                    turn.main_card_id,
                    turn.ended_at,
                )
                for turn in turns
            ],
            "command_count": command_count,
            "room_state": room.state,
            "members": [
                (member.account_id, member.is_ready, member.left_at)
                for member in members
            ],
        }


def test_disconnect_and_reconnect_reads_keep_domain_state():
    with game_fixture() as fixture:
        room_id = _add_room_members(fixture, {0: True, 1: True})
        before = _domain_snapshot(fixture.game_session_id, room_id)

        async def disconnect_both():
            await game_manager.account_disconnect(
                fixture.game_session_id,
                fixture.account_by_seat[0],
            )
            await game_manager.account_disconnect(
                fixture.game_session_id,
                fixture.account_by_seat[1],
            )

        asyncio.run(disconnect_both())

        view_actor = get_game_view(fixture)
        view_other = get_game_view(fixture, seat=1)
        context = get_decision_context(fixture)
        private_view = get_current_action_private_view(fixture)

        after = _domain_snapshot(fixture.game_session_id, room_id)
        assert after == before

        assert context.decision_type == "HandleMainCard"
        assert private_view.value == 11
        assert view_actor.id == fixture.game_session_id
        assert (
            view_actor.viewer_account_id ==
            fixture.account_by_seat[fixture.acting_seat]
        )
        assert view_other.viewer_account_id == fixture.account_by_seat[1]


def test_reconnect_restores_same_private_main_card():
    with game_fixture() as fixture:
        first = get_current_action_private_view(fixture)
        second = get_current_action_private_view(fixture)
        assert first.value == second.value == 11

        with Session(engine) as session:
            game_session = session.get(GameSession, fixture.game_session_id)
            assert game_session is not None
            assert game_session.state_revision == 5

            turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert turn.main_card_id == fixture.main_card_id
            deadline_before_replace = turn.deadline_at

            main_card = session.get(GameCard, fixture.main_card_id)
            assert main_card is not None
            assert main_card.location == "PendingAction"
            assert main_card.face_up is False

            draw_pile_count = session.execute(
                select(func.count()).select_from(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.location == "DrawPile",
                )
            ).scalar_one()
            assert draw_pile_count == 10

        outcome = replace(fixture, uuid.uuid4(), position=0)
        assert outcome.status == "Accepted"

        with Session(engine) as session:
            game_session = session.get(GameSession, fixture.game_session_id)
            assert game_session is not None
            assert game_session.state_revision == 6

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].deadline_at == deadline_before_replace
            assert turns[0].ended_at is not None
            assert turns[1].ended_at is None
            assert turns[1].deadline_at > deadline_before_replace


def test_ability_window_stable_across_reconnect():
    with game_fixture(main_card_value=7) as fixture:
        outcome = discard_with_ability(fixture, uuid.uuid4(), "Peek")
        assert outcome.status == "Accepted"

        first = get_decision_context(fixture)
        second = get_decision_context(fixture)
        assert first.decision_type == "ChooseAbilityTarget"
        assert first.ability_targets is not None
        assert second.ability_targets is not None
        assert (
            first.ability_targets.decision_token ==
            second.ability_targets.decision_token
        )
        assert (
            first.ability_targets.ability_deadline_at ==
            second.ability_targets.ability_deadline_at
        )

        with Session(engine) as session:
            game_session = session.get(GameSession, fixture.game_session_id)
            assert game_session is not None
            assert game_session.state_revision == 6

            turn = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert turn.state == "AwaitingAbilityTarget"

            abilities = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_turn_id == turn.id,
                )
            ).scalars().all()
            assert len(abilities) == 1
            assert abilities[0].ended_at is None
            assert abilities[0].ability_type == "Peek"

        confirm_outcome = confirm_ability_target(
            fixture,
            uuid.uuid4(),
            first.ability_targets.decision_token,
            {"kind": "PeekTarget", "position": 1},
        )
        assert confirm_outcome.status == "Accepted"


def test_timeout_and_player_command_race_has_single_winner():
    with game_fixture(
        deadline_offset=timedelta(seconds=-5),
    ) as fixture:
        results: dict[str, object] = {}
        barrier = threading.Barrier(2)

        def run_expire():
            barrier.wait()
            try:
                with Session(engine) as session:
                    results["expire"] = game.expire_game_turn(
                        session,
                        fixture.game_session_id,
                    )
            except Exception as exc:
                results["expire_error"] = exc

        def run_replace():
            barrier.wait()
            try:
                results["replace"] = replace(
                    fixture,
                    uuid.uuid4(),
                    position=0,
                )
            except Exception as exc:
                results["replace_error"] = exc

        threads = [
            threading.Thread(target=run_expire),
            threading.Thread(target=run_replace),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert "expire_error" not in results, results.get("expire_error")
        assert "replace_error" not in results, results.get("replace_error")

        expire_result = results["expire"]
        replace_outcome = results["replace"]
        if replace_outcome.status == "Accepted":
            assert expire_result.status == "NotDue"
        else:
            assert expire_result.status == "Transitioned"
            assert replace_outcome.reason in (
                "GAMETURN_TIMEOUT",
                "GAMETURN_STATE_ERROR",
                "REQUESTER_WRONG",
                "INVALID_GAME_STATE",
            )

        with Session(engine) as session:
            game_session = session.get(GameSession, fixture.game_session_id)
            assert game_session is not None
            assert game_session.state == "Playing"
            assert game_session.state_revision == 6

            turns = session.execute(
                select(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                ).order_by(GameTurn.turn_number)
            ).scalars().all()
            assert len(turns) == 2
            assert turns[0].state == "Completed"
            assert turns[0].ended_at is not None
            assert turns[1].ended_at is None
            assert turns[1].game_player_id == fixture.player_by_seat[1]


def test_host_kick_racing_final_settlement_stays_consistent():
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

        cabo_outcome = call_cabo(fixture, uuid.uuid4())
        assert cabo_outcome.status == "Accepted"

        results: dict[str, object] = {}
        barrier = threading.Barrier(2)

        def settle_final_turn():
            barrier.wait()
            try:
                draw_outcome = draw_from_drawpile(
                    fixture,
                    uuid.uuid4(),
                    seat=1,
                )
                results["draw"] = draw_outcome
                if draw_outcome.status == "Accepted":
                    results["discard"] = discard(
                        fixture,
                        uuid.uuid4(),
                        seat=1,
                    )
            except OperationalError as exc:
                results["settle_deadlock"] = exc
            except Exception as exc:
                results["settle_error"] = exc

        def kick_target():
            barrier.wait()

            def operation(session: Session) -> uuid.UUID | None:
                host = session.get(
                    UserAccount,
                    fixture.account_by_seat[0],
                )
                assert host is not None
                return room_service.kick_room_member(
                    session,
                    host,
                    room_id,
                    fixture.account_by_seat[1],
                )

            try:
                results["kick"] = (
                    "ok",
                    room_service.run_room_management_with_retry(
                        operation,
                        session_factory=lambda: Session(engine),
                    ),
                )
            except exceptions.RoomOperationConflictException as exc:
                results["kick"] = ("conflict", exc)
            except OperationalError as exc:
                results["kick"] = ("deadlock_leak", exc)
            except Exception as exc:
                results["kick"] = ("unexpected", exc)

        threads = [
            threading.Thread(target=settle_final_turn),
            threading.Thread(target=kick_target),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        kick_status, kick_value = results["kick"]
        assert kick_status in ("ok", "conflict"), kick_value
        assert "settle_error" not in results, results.get("settle_error")

        with Session(engine) as session:
            room = session.get(Room, room_id)
            assert room is not None
            assert room.state == "Lobby"

            game_session = session.get(GameSession, fixture.game_session_id)
            assert game_session is not None
            assert game_session.state in ("Completed", "Aborted")
            assert game_session.ended_at is not None

            game_round = session.execute(
                select(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()

            result_count = session.execute(
                select(func.count()).select_from(GameRoundResult).where(
                    GameRoundResult.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()

            if game_session.state == "Completed":
                assert game_round.state == "Completed"
                assert result_count == 2
                assert results["draw"].status == "Accepted"
                assert results["discard"].status == "Accepted"
                if kick_status == "ok":
                    assert kick_value is None
            else:
                assert game_round.state == "Aborted"
                assert result_count == 0
                assert kick_status == "ok"
                assert isinstance(kick_value, tuple)
                assert isinstance(kick_value[0], uuid.UUID)
                if "settle_deadlock" not in results:
                    rejected_reasons = [
                        outcome.reason
                        for outcome in (
                            results.get("draw"),
                            results.get("discard"),
                        )
                        if outcome is not None and outcome.status == "Rejected"
                    ]
                    assert "GAME_ENDED" in rejected_reasons

            members = {
                member.seat_index: member
                for member in session.execute(
                    select(RoomMember).where(
                        RoomMember.room_id == room_id,
                    )
                ).scalars().all()
            }
            assert members[0].left_at is None
            assert members[0].is_ready is True
            if kick_status == "ok":
                assert members[1].left_at is not None
            else:
                assert members[1].left_at is None
