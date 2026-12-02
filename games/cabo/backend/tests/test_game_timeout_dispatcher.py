import asyncio
import uuid

from app.worker import game_timeout_dispatcher
from app.worker.game_timeout_worker import WorkerTickResult


def test_dispatch_due_timeouts_notifies_transitioned_games(monkeypatch):
    game_session_id = uuid.uuid4()
    notified: list[tuple[uuid.UUID, int]] = []

    monkeypatch.setattr(
        game_timeout_dispatcher,
        "process_due_timeouts",
        lambda: WorkerTickResult(
            transitioned_games=[(game_session_id, 7)],
            dissolved_rooms=[],
        ),
    )

    async def fake_notification(
        target_game_session_id: uuid.UUID,
        state_revision: int
    ):
        notified.append((target_game_session_id, state_revision))

    monkeypatch.setattr(
        game_timeout_dispatcher,
        "notification_game_changed",
        fake_notification,
    )

    asyncio.run(game_timeout_dispatcher.dispatch_due_timeouts())

    assert notified == [(game_session_id, 7)]


def test_dispatch_due_timeouts_disconnects_dissolved_rooms(monkeypatch):
    room_id = uuid.uuid4()
    game_session_id = uuid.uuid4()
    events: list[tuple] = []

    class FakeGameManager:
        async def game_disconnect(self, target_game_session_id):
            events.append(("game_close", target_game_session_id))

    class FakeRoomManager:
        async def room_disconnect(self, target_room_id):
            events.append(("room_close", target_room_id))

    monkeypatch.setattr(
        game_timeout_dispatcher,
        "process_due_timeouts",
        lambda: WorkerTickResult(
            transitioned_games=[],
            dissolved_rooms=[(room_id, game_session_id, 9)],
        ),
    )

    async def fake_game_notification(
        target_game_session_id,
        state_revision
    ):
        events.append(("game_changed", target_game_session_id,
                       state_revision))

    async def fake_room_notification(target_room_id):
        events.append(("room_changed", target_room_id))

    monkeypatch.setattr(
        game_timeout_dispatcher,
        "game_manager",
        FakeGameManager(),
    )
    monkeypatch.setattr(
        game_timeout_dispatcher,
        "room_manager",
        FakeRoomManager(),
    )
    monkeypatch.setattr(
        game_timeout_dispatcher,
        "notification_game_changed",
        fake_game_notification,
    )
    monkeypatch.setattr(
        game_timeout_dispatcher,
        "notification_room_changed",
        fake_room_notification,
    )

    asyncio.run(game_timeout_dispatcher.dispatch_due_timeouts())

    assert events == [
        ("game_changed", game_session_id, 9),
        ("room_changed", room_id),
        ("game_close", game_session_id),
        ("room_close", room_id),
    ]


def test_dispatcher_stops_when_shutdown_requested(monkeypatch):
    calls: list[int] = []

    monkeypatch.setattr(
        game_timeout_dispatcher,
        "process_due_timeouts",
        lambda: calls.append(1) or WorkerTickResult(
            transitioned_games=[],
            dissolved_rooms=[],
        ),
    )

    async def run_dispatcher():
        shutdown_event = asyncio.Event()
        task = asyncio.create_task(
            game_timeout_dispatcher.run_game_timeout_dispatcher(
                shutdown_event
            )
        )

        while not calls:
            await asyncio.sleep(0.01)

        shutdown_event.set()
        await asyncio.wait_for(task, timeout=2)

    asyncio.run(run_dispatcher())

    assert calls == [1]
