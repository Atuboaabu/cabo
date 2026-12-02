"""Room presence coordination.

A Room becomes paused when its last authorized WebSocket drops. Until a
member reconnects, game deadlines are not advanced by the timeout worker.
"""
import asyncio
from logging import getLogger
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import engine
from app.models import GameSession
from app.services import room as room_service
from app.websocket.manager import game_manager, room_manager
from app.websocket.notification import notification_game_changed

logger = getLogger(__name__)

def _resolve_room_id_for_game(
    game_session_id: UUID
)->UUID | None:
    with Session(engine) as session:
        return session.execute(
            select(GameSession.room_id).where(
                GameSession.id == game_session_id
            )
        ).scalar_one_or_none()

class PresenceCoordinator:
    def __init__(self) -> None:
        self._locks: dict[UUID, asyncio.Lock] = {}
        self._games_by_room: dict[UUID, set[UUID]] = {}

    def _lock(self, room_id: UUID)->asyncio.Lock:
        return self._locks.setdefault(
            room_id,
            asyncio.Lock()
        )

    async def _room_has_connections(
        self,
        room_id: UUID
    )->bool:
        if await room_manager.has_authorized_connections(room_id):
            return True

        game_ids = self._games_by_room.get(room_id)
        if game_ids is None:
            return False

        for game_session_id in list(game_ids):
            if await game_manager.has_authorized_connections(
                game_session_id
            ):
                return True
            game_ids.discard(game_session_id)

        if not game_ids:
            self._games_by_room.pop(room_id, None)
        return False

    async def _resume_room(self, room_id: UUID)->str:
        try:
            result = await asyncio.to_thread(
                room_service.execute_resume_room_after_offline,
                room_id
            )
        except Exception:
            logger.exception(
                "Room resume transition failed: room id = %s",
                room_id
            )
            return "Unchanged"

        if (result.status == "Resumed"
            and result.game_session_id is not None):
            await notification_game_changed(
                result.game_session_id,
                result.state_revision
            )
        logger.info(
            "Room presence reconnect: room_id=%s status=%s",
            room_id,
            result.status
        )
        return result.status

    async def member_connected(self, room_id: UUID)->str:
        async with self._lock(room_id):
            return await self._resume_room(room_id)

    async def member_disconnected(self, room_id: UUID)->None:
        async with self._lock(room_id):
            if await self._room_has_connections(room_id):
                return
            try:
                marked = await asyncio.to_thread(
                    room_service.execute_mark_room_all_offline,
                    room_id
                )
            except Exception:
                logger.exception(
                    "Room offline transition failed: room id = %s",
                    room_id
                )
                return
            if marked:
                logger.info(
                    "Room paused after all members disconnected: room_id=%s",
                    room_id
                )

    async def game_member_connected(
        self,
        game_session_id: UUID
    )->str:
        try:
            room_id = await asyncio.to_thread(
                _resolve_room_id_for_game,
                game_session_id
            )
        except Exception:
            logger.exception(
                "Room lookup failed: game id = %s",
                game_session_id
            )
            return "Unchanged"
        if room_id is None:
            return "Unchanged"

        self._games_by_room.setdefault(room_id, set()).add(
            game_session_id
        )
        return await self.member_connected(room_id)

    async def game_member_disconnected(
        self,
        game_session_id: UUID
    )->None:
        room_id = None
        for candidate_room_id, game_ids in self._games_by_room.items():
            if game_session_id in game_ids:
                room_id = candidate_room_id
                break

        if room_id is None:
            try:
                room_id = await asyncio.to_thread(
                    _resolve_room_id_for_game,
                    game_session_id
                )
            except Exception:
                logger.exception(
                    "Room lookup failed: game id = %s",
                    game_session_id
                )
                return
        if room_id is None:
            return

        async with self._lock(room_id):
            game_ids = self._games_by_room.get(room_id)
            if game_ids is not None:
                if await game_manager.has_authorized_connections(
                    game_session_id
                ):
                    return
                game_ids.discard(game_session_id)
            elif await game_manager.has_authorized_connections(
                game_session_id
            ):
                return

            if await self._room_has_connections(room_id):
                return
            try:
                marked = await asyncio.to_thread(
                    room_service.execute_mark_room_all_offline,
                    room_id
                )
            except Exception:
                logger.exception(
                    "Room offline transition failed: room id = %s",
                    room_id
                )
                return
            if marked:
                logger.info(
                    "Room paused after all members disconnected: room_id=%s",
                    room_id
                )

presence = PresenceCoordinator()
