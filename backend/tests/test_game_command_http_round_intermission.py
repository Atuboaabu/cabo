import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.config import settings
from app.models import AuthSession, UserAccount
from app.services import auth, game, game_command
from test_game_turn_orchestrator import (_finish_cabo_round, engine,
                                         game_fixture)

ORIGIN = settings.allowed_origins[0]


@pytest.fixture
def command_engine(monkeypatch):
    # Command executors open their own Session(engine); bind them to the test DB.
    monkeypatch.setattr(game_command, "engine", engine)


@contextmanager
def _auth_tokens(fixture, seats):
    tokens = {}
    with Session(engine) as session:
        for seat in seats:
            account = session.get(UserAccount, fixture.account_by_seat[seat])
            assert account is not None
            tokens[seat] = auth.create_auth_session(session, account)
    try:
        yield tokens
    finally:
        with Session(engine) as session:
            session.execute(
                delete(AuthSession).where(
                    AuthSession.account_id.in_(
                        list(fixture.account_by_seat.values())
                    )
                )
            )
            session.commit()


def _post(client, fixture, token, command, body):
    return client.post(
        f"/games/{fixture.game_session_id}/commands/{command}",
        json=body,
        headers={
            "origin": ORIGIN,
            "cookie": f"session_token={token}",
        },
    )


def _view(fixture, seat):
    # GET endpoints use the app engine, not the test DB; read views directly.
    with Session(engine) as session:
        user = session.get(UserAccount, fixture.account_by_seat[seat])
        assert user is not None
        return game.get_game_view(session, user, fixture.game_session_id)


def _intermission_fixture():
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


def test_http_ready_flow_starts_round_and_reports_ready_state(
    client, command_engine
):
    with _intermission_fixture() as fixture:
        _finish_cabo_round(fixture, (1,))

        with _auth_tokens(fixture, (0, 1)) as tokens:
            intermission_view = _view(fixture, 1)
            assert intermission_view.phase == "RoundIntermission"
            assert intermission_view.schema_version == 2
            assert intermission_view.ready_deadline_at is not None
            assert all(
                player.next_round_ready is False
                for player in intermission_view.players
            )
            assert all(
                player.hand_cards == []
                for player in intermission_view.players
            )

            first_ready = _post(
                client,
                fixture,
                tokens[0],
                "ready-for-next-round",
                {"request_id": str(uuid.uuid4())},
            )
            assert first_ready.status_code == 200
            first_payload = first_ready.json()
            assert first_payload["status"] == "Accepted"
            assert first_payload["replayed"] is False
            assert first_payload["ready_result"] == {
                "all_players_ready": False
            }

            ready_view = _view(fixture, 1)
            assert ready_view.phase == "RoundIntermission"
            ready_flags = {
                player.account_id: player.next_round_ready
                for player in ready_view.players
            }
            assert ready_flags == {
                fixture.account_by_seat[0]: True,
                fixture.account_by_seat[1]: False,
            }

            second_ready = _post(
                client,
                fixture,
                tokens[1],
                "ready-for-next-round",
                {"request_id": str(uuid.uuid4())},
            )
            assert second_ready.status_code == 200
            second_payload = second_ready.json()
            assert second_payload["status"] == "Accepted"
            assert second_payload["ready_result"] == {
                "all_players_ready": True
            }

            started_view = _view(fixture, 0)
            assert started_view.phase == "InitialPeek"
            assert started_view.ready_deadline_at is None
            assert started_view.initial_peek_deadline_at is not None


def test_http_ready_replay_and_waiting_period_rejections(
    client, command_engine
):
    with _intermission_fixture() as fixture:
        _finish_cabo_round(fixture, (1,))

        with _auth_tokens(fixture, (0, 1)) as tokens:
            request_id = str(uuid.uuid4())
            accepted = _post(
                client,
                fixture,
                tokens[0],
                "ready-for-next-round",
                {"request_id": request_id},
            )
            assert accepted.status_code == 200
            assert accepted.json()["status"] == "Accepted"
            assert accepted.json()["replayed"] is False

            replayed = _post(
                client,
                fixture,
                tokens[0],
                "ready-for-next-round",
                {"request_id": request_id},
            )
            assert replayed.status_code == 200
            assert replayed.json()["status"] == "Accepted"
            assert replayed.json()["replayed"] is True

            duplicate = _post(
                client,
                fixture,
                tokens[0],
                "ready-for-next-round",
                {"request_id": str(uuid.uuid4())},
            )
            assert duplicate.status_code == 200
            duplicate_payload = duplicate.json()
            assert duplicate_payload["status"] == "Rejected"
            assert duplicate_payload["reason"] == "INVALID_GAME_STATE"

            waiting_draw = _post(
                client,
                fixture,
                tokens[1],
                "draw-from-drawpile",
                {"request_id": str(uuid.uuid4())},
            )
            assert waiting_draw.status_code == 200
            waiting_draw_payload = waiting_draw.json()
            assert waiting_draw_payload["status"] == "Rejected"
            assert waiting_draw_payload["reason"] == "ROUND_INTERMISSION"
            assert waiting_draw_payload["draw_pile_result"] is None

            waiting_cabo = _post(
                client,
                fixture,
                tokens[1],
                "call-cabo",
                {"request_id": str(uuid.uuid4())},
            )
            assert waiting_cabo.status_code == 200
            waiting_cabo_payload = waiting_cabo.json()
            assert waiting_cabo_payload["status"] == "Rejected"
            assert waiting_cabo_payload["reason"] == "ROUND_INTERMISSION"

            still_intermission = _view(fixture, 0)
            assert still_intermission.phase == "RoundIntermission"


def test_http_ready_rejected_when_round_not_intermission(
    client, command_engine
):
    with game_fixture() as fixture:
        with _auth_tokens(fixture, (0, 1)) as tokens:
            response = _post(
                client,
                fixture,
                tokens[0],
                "ready-for-next-round",
                {"request_id": str(uuid.uuid4())},
            )

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "Rejected"
        assert payload["reason"] == "INVALID_GAME_STATE"
