from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (GameRound, GameSession, GameTurn, GameTurnAbility,
                        Room, RoomMember)
from app.services import room as room_service
from app.worker.game_timeout_worker import (find_abandoned_room_ids,
                                            find_expired_game_turn_ids)

from test_room_lifecycle import room_fixture


engine = create_engine(
    url=settings.test_database_url,
    echo=settings.sql_echo,
)


def test_all_offline_pauses_turn_timeout_and_resume_shifts_deadlines():
    with room_fixture(
        room_state="Playing",
        seats=(0, 1, 2),
    ) as fixture:
        now = datetime.now(timezone.utc)
        with Session(engine) as session:
            game_turn = session.get(GameTurn, fixture.game_turn_id)
            assert game_turn is not None
            game_turn.started_at = now - timedelta(seconds=120)
            game_turn.deadline_at = now - timedelta(seconds=5)

            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_turn_id == fixture.game_turn_id
                )
            ).scalar_one()
            ability.ability_deadline_at = now - timedelta(seconds=5)

            room = session.get(Room, fixture.room_id)
            assert room is not None
            room.all_offline_since = now - timedelta(seconds=60)
            session.commit()

        with Session(engine) as session:
            expired = find_expired_game_turn_ids(session, 100, [])
        assert fixture.game_session_id not in expired

        with Session(engine) as session:
            result = room_service.resume_room_after_offline(
                session,
                fixture.room_id
            )
        assert result.status == "Resumed"
        assert result.game_session_id == fixture.game_session_id
        assert result.state_revision == 6

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.all_offline_since is None

            game_turn = session.get(GameTurn, fixture.game_turn_id)
            assert game_turn is not None
            assert game_turn.deadline_at > now + timedelta(seconds=50)

            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_turn_id == fixture.game_turn_id
                )
            ).scalar_one()
            assert ability.ability_deadline_at > now + timedelta(seconds=10)

            game_session = session.get(
                GameSession,
                fixture.game_session_id
            )
            assert game_session is not None
            assert game_session.state_revision == 6

            expired = find_expired_game_turn_ids(session, 100, [])
            assert fixture.game_session_id not in expired


def test_resume_after_offline_limit_dissolves_room():
    with room_fixture(
        room_state="Playing",
        seats=(0, 1, 2),
    ) as fixture:
        now = datetime.now(timezone.utc)
        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            room.all_offline_since = now - timedelta(
                seconds=settings.room_offline_dissolve_seconds + 60
            )
            session.commit()

        with Session(engine) as session:
            result = room_service.resume_room_after_offline(
                session,
                fixture.room_id
            )
        assert result.status == "Dissolved"
        assert result.game_session_id == fixture.game_session_id
        assert result.state_revision == 6

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.state == "Closed"
            assert room.all_offline_since is None

            game_session = session.get(
                GameSession,
                fixture.game_session_id
            )
            assert game_session is not None
            assert game_session.state == "Aborted"
            assert game_session.ended_at is not None

            game_round = session.get(GameRound, fixture.game_round_id)
            assert game_round is not None
            assert game_round.state == "Aborted"

            game_turn = session.get(GameTurn, fixture.game_turn_id)
            assert game_turn is not None
            assert game_turn.state == "Aborted"

            members = session.execute(
                select(RoomMember).where(
                    RoomMember.room_id == fixture.room_id,
                    RoomMember.left_at.is_(None)
                )
            ).scalars().all()
            assert members == []


def test_dissolve_abandoned_room_rechecks_cutoff():
    with room_fixture(
        room_state="Playing",
        seats=(0, 1, 2),
    ) as fixture:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=600)
        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            room.all_offline_since = now - timedelta(seconds=700)
            session.commit()

        with Session(engine) as session:
            found = find_abandoned_room_ids(session, 100, [], cutoff)
        assert fixture.room_id in found

        with Session(engine) as session:
            result = room_service.dissolve_abandoned_room(
                session,
                fixture.room_id,
                cutoff
            )
        assert result.dissolved is True
        assert result.game_session_id == fixture.game_session_id
        assert result.state_revision == 6

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.state == "Closed"
            assert room.all_offline_since is None

            game_session = session.get(
                GameSession,
                fixture.game_session_id
            )
            assert game_session is not None
            assert game_session.state == "Aborted"

        with Session(engine) as session:
            again = room_service.dissolve_abandoned_room(
                session,
                fixture.room_id,
                cutoff
            )
        assert again.dissolved is False


def test_find_abandoned_room_ids_ignores_recent_offline():
    with room_fixture(
        room_state="Lobby",
        seats=(0, 1),
        with_game=False,
    ) as fixture:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=600)
        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            room.all_offline_since = now - timedelta(seconds=60)
            session.commit()

        with Session(engine) as session:
            found = find_abandoned_room_ids(session, 100, [], cutoff)
        assert fixture.room_id not in found

        with Session(engine) as session:
            result = room_service.dissolve_abandoned_room(
                session,
                fixture.room_id,
                cutoff
            )
            assert result.dissolved is False

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.state == "Lobby"


def test_dissolve_abandoned_lobby_room_closes_without_game():
    with room_fixture(
        room_state="Lobby",
        seats=(0, 1),
        with_game=False,
    ) as fixture:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=600)
        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            room.all_offline_since = now - timedelta(seconds=700)
            session.commit()

        with Session(engine) as session:
            result = room_service.dissolve_abandoned_room(
                session,
                fixture.room_id,
                cutoff
            )
        assert result.dissolved is True
        assert result.game_session_id is None
        assert result.state_revision is None

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.state == "Closed"

            members = session.execute(
                select(RoomMember).where(
                    RoomMember.room_id == fixture.room_id,
                    RoomMember.left_at.is_(None)
                )
            ).scalars().all()
            assert members == []


def test_mark_room_all_offline_sets_marker_once():
    with room_fixture(
        room_state="Lobby",
        seats=(0, 1),
        with_game=False,
    ) as fixture:
        with Session(engine) as session:
            assert room_service.mark_room_all_offline(
                session,
                fixture.room_id
            ) is True

        with Session(engine) as session:
            assert room_service.mark_room_all_offline(
                session,
                fixture.room_id
            ) is False

        with Session(engine) as session:
            room = session.get(Room, fixture.room_id)
            assert room is not None
            assert room.all_offline_since is not None
