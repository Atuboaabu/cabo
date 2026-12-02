from uuid import UUID
from logging import getLogger

from app.websocket.manager import room_manager, game_manager

logger = getLogger(__name__)

async def notification_room_changed(
    room_id: UUID
)->None:
    try:
        await room_manager.broadcast(
            room_id,
            {
                "type": "room.changed",
                "room_id": str(room_id)
            }
        )
    except Exception:
        logger.exception(
            "Room notification changed failed: room id = %s",
            room_id
        )
    
async def notification_game_changed(
    game_session_id: UUID,
    state_revision: int | None = None
)->None:
    payload = {
        "type": "game.changed",
        "game_session_id": str(game_session_id)
    }
    # A comparable revision lets clients drop duplicate hints; the View is
    # still the only state source.
    if state_revision is not None:
        payload["state_revision"] = state_revision
    try:
        await game_manager.broadcast(
            game_session_id,
            payload
        )
    except Exception:
        logger.exception(
            "Game notification changed failed: game session id = %s",
            game_session_id
        )