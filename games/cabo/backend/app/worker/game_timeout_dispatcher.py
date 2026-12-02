import asyncio
from logging import getLogger

from app.config import settings
from app.websocket.notification import notification_game_changed
from app.worker.game_timeout_worker import process_due_timeouts

logger = getLogger(__name__)

async def dispatch_due_timeouts()->None:
    transitioned_games = await asyncio.to_thread(
        process_due_timeouts
    )
    for game_session_id, state_revision in transitioned_games:
        await notification_game_changed(
            game_session_id,
            state_revision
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
