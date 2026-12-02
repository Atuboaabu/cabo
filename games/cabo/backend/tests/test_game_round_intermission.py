import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.game_logic import INITIAL_PEEK_DURATION_SECONDS
from app.models import (GameCard, GameCommandRequest, GamePlayer, GameRound,
                        GameSession, GameTurn, Room, UserAccount)
from app.services import game, game_command
from app.services import room as room_service

from test_game_turn_orchestrator import (_add_room_members,
                                         _finish_cabo_round, call_cabo,
                                         discard, draw_from_drawpile,
                                         engine, game_fixture)

FULL_DECK_SIZE = 52


def _ready(fixture, request_id=None, seat=0):
    request_id = request_id if request_id is not None else uuid.uuid4()
    with Session(engine) as session:
        user = session.get(UserAccount, fixture.account_by_seat[seat])
        assert user is not None
        return game_command.ready_for_next_round_command(
            session,
            user,
            fixture.game_session_id,
            request_id,
        )


def _view(fixture, seat):
    with Session(engine) as session:
        user = session.get(UserAccount, fixture.account_by_seat[seat])
        assert user is not None
        return game.get_game_view(
            session,
            user,
            fixture.game_session_id,
        )


def _second_round(session: Session, game_session_id: uuid.UUID) -> GameRound:
    return session.execute(
        select(GameRound).where(
            GameRound.game_session_id == game_session_id,
            GameRound.round_number == 2,
        )
    ).scalar_one()


def _round_card_count(
    session: Session,
    game_session_id: uuid.UUID,
    game_round_id: uuid.UUID,
) -> int:
    return session.execute(
        select(func.count()).select_from(GameCard).where(
            GameCard.game_session_id == game_session_id,
            GameCard.game_round_id == game_round_id,
        )
    ).scalar_one()


def _force_ready_deadline_past(fixture) -> None:
    with Session(engine) as session:
        game_round = _second_round(session, fixture.game_session_id)
        game_round.ready_deadline_at = (
            datetime.now(timezone.utc) - timedelta(seconds=1)
        )
        session.commit()


def _expire_intermission(fixture):
    with Session(engine) as session:
        return game.expire_round_intermission(
            session,
            fixture.game_session_id,
        )


def _entered_intermission_fixture():
    return game_fixture(
        seats=(0, 1),
        acting_seat=0,
        turn_state="AwaitingAction",
        draw_pile_count=10,
        hand_values_by_seat={
            0: (1, 1, 1, 1),
            1: (2, 2, 3, 3),
        },
    )


def test_intermission_exposes_no_next_round_cards_or_timing():
    with _entered_intermission_fixture() as fixture:
        _finish_cabo_round(fixture, (1,))

        with Session(engine) as session:
            next_round = _second_round(session, fixture.game_session_id)
            assert next_round.state == "RoundIntermission"
            assert next_round.initial_peek_deadline_at is None

            completed_round = session.get(GameRound, fixture.game_round_id)
            assert completed_round is not None
            assert completed_round.ended_at is not None
            assert next_round.ready_deadline_at == (
                completed_round.ended_at + timedelta(seconds=30)
            )

            assert _round_card_count(
                session, fixture.game_session_id, next_round.id
            ) == 0

            turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert turn_count == 2

        for seat in (0, 1):
            view = _view(fixture, seat)
            assert view.phase == "RoundIntermission"
            assert view.active_turn is None
            assert view.ready_deadline_at is not None
            assert view.initial_peek_deadline_at is None
            assert view.draw_pile.card_count == 0
            assert all(
                player.hand_cards == []
                for player in view.players
            )
            assert all(
                player.next_round_ready is False
                for player in view.players
            )
            assert '"value":' not in view.model_dump_json()


def test_all_players_ready_starts_round_from_start_moment():
    with _entered_intermission_fixture() as fixture:
        _finish_cabo_round(fixture, (1,))

        first_ready = _ready(fixture, seat=0)
        assert first_ready.status == "Accepted"
        assert first_ready.replayed is False
        assert first_ready.ready_result is not None
        assert first_ready.ready_result.all_players_ready is False

        viewing_ready = _view(fixture, 1)
        assert viewing_ready.phase == "RoundIntermission"
        ready_flags = {
            player.account_id: player.next_round_ready
            for player in viewing_ready.players
        }
        assert ready_flags == {
            fixture.account_by_seat[0]: True,
            fixture.account_by_seat[1]: False,
        }

        second_ready = _ready(fixture, seat=1)
        assert second_ready.status == "Accepted"
        assert second_ready.ready_result is not None
        assert second_ready.ready_result.all_players_ready is True

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Playing"

            next_round = _second_round(session, fixture.game_session_id)
            assert next_round.state == "InitialReveal"
            assert next_round.ready_deadline_at is None
            assert next_round.initial_peek_deadline_at is not None
            assert next_round.initial_peek_deadline_at - (
                next_round.started_at
            ) == timedelta(seconds=INITIAL_PEEK_DURATION_SECONDS)

            assert _round_card_count(
                session, fixture.game_session_id, next_round.id
            ) == FULL_DECK_SIZE

            active_turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn_count == 0

        started_view = _view(fixture, 0)
        assert started_view.phase == "InitialPeek"
        assert started_view.ready_deadline_at is None
        assert started_view.initial_peek_deadline_at is not None
        assert started_view.draw_pile.card_count == FULL_DECK_SIZE - 9


def test_ready_is_idempotent_and_duplicate_ready_is_rejected():
    with _entered_intermission_fixture() as fixture:
        _finish_cabo_round(fixture, (1,))

        with Session(engine) as session:
            revision_before = session.get(
                GameSession,
                fixture.game_session_id,
            ).state_revision

        request_id = uuid.uuid4()
        first = _ready(fixture, request_id=request_id, seat=0)
        assert first.status == "Accepted"
        assert first.replayed is False

        replay = _ready(fixture, request_id=request_id, seat=0)
        assert replay.status == "Accepted"
        assert replay.replayed is True

        duplicate = _ready(fixture, seat=0)
        assert duplicate.status == "Rejected"
        assert duplicate.reason == "INVALID_GAME_STATE"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == revision_before + 1

            player = session.get(GamePlayer, fixture.player_by_seat[0])
            assert player is not None
            assert player.next_round_ready is True

            ready_requests = session.execute(
                select(GameCommandRequest).where(
                    GameCommandRequest.game_session_id
                    == fixture.game_session_id,
                    GameCommandRequest.command_type == (
                        "ReadyForNextRound"
                    ),
                )
            ).scalars().all()
            assert len(ready_requests) == 2
            statuses = sorted(request.status for request in ready_requests)
            assert statuses == ["Accepted", "Rejected"]

            next_round = _second_round(session, fixture.game_session_id)
            assert next_round.state == "RoundIntermission"


def test_expiry_starts_round_once_and_only_after_deadline():
    with _entered_intermission_fixture() as fixture:
        _finish_cabo_round(fixture, (1,))

        not_due = _expire_intermission(fixture)
        assert not_due.status == "NotDue"

        with Session(engine) as session:
            revision_before = session.get(
                GameSession,
                fixture.game_session_id,
            ).state_revision

        _force_ready_deadline_past(fixture)

        first = _expire_intermission(fixture)
        assert first.status == "Transitioned"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == revision_before + 1

            next_round = _second_round(session, fixture.game_session_id)
            assert next_round.state == "InitialReveal"
            assert next_round.ready_deadline_at is None
            assert next_round.initial_peek_deadline_at is not None
            assert _round_card_count(
                session, fixture.game_session_id, next_round.id
            ) == FULL_DECK_SIZE

            round_count = session.execute(
                select(func.count()).select_from(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert round_count == 2

        second = _expire_intermission(fixture)
        assert second.status == "NotApplicable"

        with Session(engine) as session:
            revision_after_second = session.get(
                GameSession,
                fixture.game_session_id,
            ).state_revision
            assert revision_after_second == revision_before + 1

            next_round = _second_round(session, fixture.game_session_id)
            assert _round_card_count(
                session, fixture.game_session_id, next_round.id
            ) == FULL_DECK_SIZE


def test_waiting_period_commands_rejected_without_side_effects():
    with _entered_intermission_fixture() as fixture:
        _finish_cabo_round(fixture, (1,))

        with Session(engine) as session:
            revision_before = session.get(
                GameSession,
                fixture.game_session_id,
            ).state_revision

        draw_outcome = draw_from_drawpile(fixture, uuid.uuid4())
        assert draw_outcome.status == "Rejected"
        assert draw_outcome.reason == "ROUND_INTERMISSION"
        assert draw_outcome.draw_pile_result is None

        cabo_outcome = call_cabo(fixture, uuid.uuid4())
        assert cabo_outcome.status == "Rejected"
        assert cabo_outcome.reason == "ROUND_INTERMISSION"

        discard_outcome = discard(fixture, uuid.uuid4())
        assert discard_outcome.status == "Rejected"
        assert discard_outcome.reason == "ROUND_INTERMISSION"

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state_revision == revision_before

            turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                )
            ).scalar_one()
            assert turn_count == 2

            next_round = _second_round(session, fixture.game_session_id)
            assert next_round.state == "RoundIntermission"
            assert _round_card_count(
                session, fixture.game_session_id, next_round.id
            ) == 0

        assert _ready(fixture, seat=0).status == "Accepted"
        assert _ready(fixture, seat=1).status == "Accepted"
        assert _view(fixture, 0).phase == "InitialPeek"


def test_last_ready_and_expiry_race_starts_round_exactly_once():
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
        _finish_cabo_round(fixture, (1, 2))

        assert _ready(fixture, seat=0).status == "Accepted"
        assert _ready(fixture, seat=1).status == "Accepted"

        _force_ready_deadline_past(fixture)

        barrier = threading.Barrier(2)
        outcomes: dict[str, str] = {}
        errors: list[BaseException] = []

        def ready_worker() -> None:
            try:
                with Session(engine) as session:
                    user = session.get(
                        UserAccount,
                        fixture.account_by_seat[2],
                    )
                    assert user is not None
                    barrier.wait(timeout=10)
                    outcome = game_command.ready_for_next_round_command(
                        session,
                        user,
                        fixture.game_session_id,
                        uuid.uuid4(),
                    )
                outcomes["ready"] = outcome.status
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        def expiry_worker() -> None:
            try:
                with Session(engine) as session:
                    barrier.wait(timeout=10)
                    result = game.expire_round_intermission(
                        session,
                        fixture.game_session_id,
                    )
                outcomes["expiry"] = result.status
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [
            threading.Thread(target=ready_worker),
            threading.Thread(target=expiry_worker),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)

        assert not errors
        assert set(outcomes) == {"ready", "expiry"}
        ready_started = outcomes["ready"] == "Accepted"
        expiry_started = outcomes["expiry"] == "Transitioned"
        assert ready_started != expiry_started

        with Session(engine) as session:
            next_round = _second_round(session, fixture.game_session_id)
            assert next_round.state == "InitialReveal"
            assert next_round.ready_deadline_at is None
            assert _round_card_count(
                session, fixture.game_session_id, next_round.id
            ) == FULL_DECK_SIZE

            activation_count = session.execute(
                select(func.count()).select_from(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.state == "InitialReveal",
                )
            ).scalar_one()
            assert activation_count == 1

            active_turn_count = session.execute(
                select(func.count()).select_from(GameTurn).where(
                    GameTurn.game_session_id == fixture.game_session_id,
                    GameTurn.ended_at.is_(None),
                )
            ).scalar_one()
            assert active_turn_count == 0


def test_kick_during_intermission_aborts_game_without_new_round():
    with _entered_intermission_fixture() as fixture:
        room_id = _add_room_members(fixture, {0: True, 1: True})
        _finish_cabo_round(fixture, (1,))

        with Session(engine) as session:
            host = session.get(UserAccount, fixture.account_by_seat[0])
            assert host is not None
            aborted_game = room_service.kick_room_member(
                session,
                host,
                room_id,
                fixture.account_by_seat[1],
            )
        assert aborted_game is not None
        assert aborted_game[0] == fixture.game_session_id

        with Session(engine) as session:
            game_session = session.get(
                GameSession,
                fixture.game_session_id,
            )
            assert game_session is not None
            assert game_session.state == "Aborted"
            assert game_session.ended_at is not None

            room = session.get(Room, room_id)
            assert room is not None
            assert room.state == "Lobby"

            completed_round = session.get(GameRound, fixture.game_round_id)
            assert completed_round is not None
            assert completed_round.state == "Completed"

            next_round = _second_round(session, fixture.game_session_id)
            assert next_round.state == "Aborted"
            assert next_round.ended_at is not None
            assert next_round.ready_deadline_at is None
            assert _round_card_count(
                session, fixture.game_session_id, next_round.id
            ) == 0

            active_round_count = session.execute(
                select(func.count()).select_from(GameRound).where(
                    GameRound.game_session_id == fixture.game_session_id,
                    GameRound.state.in_((
                        "RoundIntermission", "InitialReveal", "Playing",
                        "FinalTurns", "Settling",
                    )),
                )
            ).scalar_one()
            assert active_round_count == 0

        assert _expire_intermission(fixture).status == "NotApplicable"

        after_abort_ready = _ready(fixture, seat=0)
        assert after_abort_ready.status == "Rejected"
        assert after_abort_ready.reason == "GAME_ENDED"


def test_reconnect_view_recovers_ready_state_and_deadline():
    with _entered_intermission_fixture() as fixture:
        _finish_cabo_round(fixture, (1,))
        assert _ready(fixture, seat=1).status == "Accepted"

        first_view = _view(fixture, 0)
        reconnected_view = _view(fixture, 1)

        assert first_view.phase == "RoundIntermission"
        assert reconnected_view.phase == "RoundIntermission"
        assert first_view.ready_deadline_at == (
            reconnected_view.ready_deadline_at
        )
        assert first_view.state_revision == reconnected_view.state_revision
        assert {
            player.account_id: player.next_round_ready
            for player in reconnected_view.players
        } == {
            fixture.account_by_seat[0]: False,
            fixture.account_by_seat[1]: True,
        }
        assert all(
            player.hand_cards == []
            for player in reconnected_view.players
        )
        assert '"value":' not in reconnected_view.model_dump_json()
