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
    
async def notification_game_swapped(
    game_session_id: UUID,
    state_revision: int | None,
    actor_account_id: UUID,
    own_position: int,
    other_owner_account_id: UUID,
    other_position: int
)->None:
    # One-shot public notice for an executed Swap: both players and both
    # endpoint positions, never card values or internal IDs (player-views.md
    # §4). Missed notices are not replayed on reconnect; the View stays the
    # only state source.
    payload = {
        "type": "game.swapped",
        "game_session_id": str(game_session_id),
        "actor_account_id": str(actor_account_id),
        "own_position": own_position,
        "other_owner_account_id": str(other_owner_account_id),
        "other_position": other_position
    }
    if state_revision is not None:
        payload["state_revision"] = state_revision
    try:
        await game_manager.broadcast(
            game_session_id,
            payload
        )
    except Exception:
        logger.exception(
            "Game notification swapped failed: game session id = %s",
            game_session_id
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