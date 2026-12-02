import asyncio
import uuid

from app.services.room import RoomResumeResult
from app.websocket import presence as presence_module


def test_member_disconnected_skips_while_any_connection_authorized(
    monkeypatch
):
    room_id = uuid.uuid4()
    marked: list[uuid.UUID] = []

    async def fake_room_has(room_id):
        return True

    async def fake_game_has(game_session_id):
        return False

    monkeypatch.setattr(
        presence_module.room_manager,
        "has_authorized_connections",
        fake_room_has,
    )
    monkeypatch.setattr(
        presence_module.game_manager,
        "has_authorized_connections",
        fake_game_has,
    )
    monkeypatch.setattr(
        presence_module.room_service,
        "execute_mark_room_all_offline",
        lambda target_room_id: marked.append(target_room_id) or True,
    )

    asyncio.run(
        presence_module.presence.member_disconnected(room_id)
    )

    assert marked == []


def test_game_disconnect_marks_room_offline_when_last_socket_gone(
    monkeypatch
):
    room_id = uuid.uuid4()
    game_session_id = uuid.uuid4()
    marked: list[uuid.UUID] = []

    presence_module.presence._games_by_room.clear()
    presence_module.presence._games_by_room[room_id] = {
        game_session_id
    }

    async def fake_room_has(room_id):
        return False

    async def fake_game_has(game_session_id):
        return False

    def fake_resolve(game_session_id):
        return room_id

    monkeypatch.setattr(
        presence_module.room_manager,
        "has_authorized_connections",
        fake_room_has,
    )
    monkeypatch.setattr(
        presence_module.game_manager,
        "has_authorized_connections",
        fake_game_has,
    )
    monkeypatch.setattr(
        presence_module,
        "_resolve_room_id_for_game",
        fake_resolve,
    )
    monkeypatch.setattr(
        presence_module.room_service,
        "execute_mark_room_all_offline",
        lambda target_room_id: marked.append(target_room_id) or True,
    )

    try:
        asyncio.run(
            presence_module.presence.game_member_disconnected(
                game_session_id
            )
        )
        assert marked == [room_id]
        assert game_session_id not in presence_module.presence\
            ._games_by_room.get(room_id, set())
    finally:
        presence_module.presence._games_by_room.clear()


def test_game_disconnect_keeps_room_online_while_other_game_socket_remains(
    monkeypatch
):
    room_id = uuid.uuid4()
    game_session_id = uuid.uuid4()
    marked: list[uuid.UUID] = []

    presence_module.presence._games_by_room.clear()
    presence_module.presence._games_by_room[room_id] = {
        game_session_id
    }

    async def fake_room_has(room_id):
        return False

    async def fake_game_has(game_session_id):
        return True

    monkeypatch.setattr(
        presence_module.room_manager,
        "has_authorized_connections",
        fake_room_has,
    )
    monkeypatch.setattr(
        presence_module.game_manager,
        "has_authorized_connections",
        fake_game_has,
    )
    monkeypatch.setattr(
        presence_module.room_service,
        "execute_mark_room_all_offline",
        lambda target_room_id: marked.append(target_room_id) or True,
    )

    try:
        asyncio.run(
            presence_module.presence.game_member_disconnected(
                game_session_id
            )
        )
        assert marked == []
        assert game_session_id in presence_module.presence\
            ._games_by_room[room_id]
    finally:
        presence_module.presence._games_by_room.clear()


def test_member_connected_notifies_game_after_resume(monkeypatch):
    room_id = uuid.uuid4()
    game_session_id = uuid.uuid4()
    notified: list[tuple[uuid.UUID, int | None]] = []

    monkeypatch.setattr(
        presence_module.room_service,
        "execute_resume_room_after_offline",
        lambda target_room_id: RoomResumeResult(
            status="Resumed",
            game_session_id=game_session_id,
            state_revision=8,
        ),
    )

    async def fake_notification(target_game_session_id, state_revision):
        notified.append((target_game_session_id, state_revision))

    monkeypatch.setattr(
        presence_module,
        "notification_game_changed",
        fake_notification,
    )

    status = asyncio.run(
        presence_module.presence.member_connected(room_id)
    )

    assert status == "Resumed"
    assert notified == [(game_session_id, 8)]


def test_member_connected_surfaces_dissolved_room(monkeypatch):
    room_id = uuid.uuid4()
    notified: list[tuple] = []

    monkeypatch.setattr(
        presence_module.room_service,
        "execute_resume_room_after_offline",
        lambda target_room_id: RoomResumeResult(status="Dissolved"),
    )

    async def fake_notification(target_game_session_id, state_revision):
        notified.append((target_game_session_id, state_revision))

    monkeypatch.setattr(
        presence_module,
        "notification_game_changed",
        fake_notification,
    )

    status = asyncio.run(
        presence_module.presence.member_connected(room_id)
    )

    assert status == "Dissolved"
    assert notified == []
