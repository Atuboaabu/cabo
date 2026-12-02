import asyncio
from logging import getLogger

from app.config import settings
from app.websocket.manager import game_manager, room_manager
from app.websocket.notification import (notification_game_changed,
                                        notification_room_changed)
from app.worker.game_timeout_worker import process_due_timeouts

logger = getLogger(__name__)

async def dispatch_due_timeouts()->None:
    result = await asyncio.to_thread(
        process_due_timeouts
    )
    for game_session_id, state_revision in result.transitioned_games:
        await notification_game_changed(
            game_session_id,
            state_revision
        )

    for room_id, game_session_id, state_revision in result.dissolved_rooms:
        try:
            # Any member reconnecting to a dissolved Room must be told before
            # the sockets are closed, then verify through the authoritative
            # Room/current check instead of trusting the close itself.
            if game_session_id is not None:
                await notification_game_changed(
                    game_session_id,
                    state_revision
                )
            await notification_room_changed(room_id)
            if game_session_id is not None:
                await game_manager.game_disconnect(game_session_id)
            await room_manager.room_disconnect(room_id)
        except Exception:
            logger.exception(
                "Dissolved room notification failed: room id = %s",
                room_id
            )

async def run_game_timeout_dispatcher(
    shutdown_event: asyncio.Event
)->None:
    # Runs inside the API process so game.changed reaches its in-memory
    # WebSocket connections. Do not also run the standalone worker against the
    # same database: transitions it performs cannot be notified from here.
    while not shutdown_event.is_set():
        try:
            await dispatch_due_timeouts()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Game timeout dispatcher iteration failed")

        try:
            await asyncio.wait_for(
                shutdown_event.wait(),
                timeout=settings.game_timeout_poll_interval_seconds
            )
        except TimeoutError:
            continue
