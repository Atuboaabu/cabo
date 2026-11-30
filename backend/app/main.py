import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.exc import exception_handlers
from app.routers import auth, health, room, room_ws, game, game_ws
from app.logging_config import configure_logging
from app.worker.game_timeout_dispatcher import run_game_timeout_dispatcher

configure_logging()

@asynccontextmanager
async def lifespan(app: FastAPI):
    shutdown_event = asyncio.Event()
    dispatcher_task = asyncio.create_task(
        run_game_timeout_dispatcher(shutdown_event)
    )
    try:
        yield
    finally:
        shutdown_event.set()
        dispatcher_task.cancel()
        try:
            await dispatcher_task
        except asyncio.CancelledError:
            pass

app = FastAPI(lifespan=lifespan)

exception_handlers.register_exception_handlers(app)

app.include_router(auth.router)
app.include_router(health.router)
app.include_router(room.router)
app.include_router(room_ws.router)
app.include_router(game.router)
app.include_router(game_ws.router)
