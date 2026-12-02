import asyncio
import uuid

from app.worker import game_timeout_dispatcher


def test_dispatch_due_timeouts_notifies_transitioned_games(monkeypatch):
    game_session_id = uuid.uuid4()
    notified: list[tuple[uuid.UUID, int]] = []

    monkeypatch.setattr(
        game_timeout_dispatcher,
        "process_due_timeouts",
        lambda: [(game_session_id, 7)],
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


def test_dispatcher_stops_when_shutdown_requested(monkeypatch):
    calls: list[int] = []

    monkeypatch.setattr(
        game_timeout_dispatcher,
        "process_due_timeouts",
        lambda: calls.append(1) or [],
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
