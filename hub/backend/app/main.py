import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import Settings
from app.database import Base, build_engine, build_session_factory
from app.errors import register_exception_handlers
from app.routers import auth, games, internal
from app.services.emailing import EmailSender, build_email_sender

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


def create_app(
    settings: Settings | None = None,
    email_sender: EmailSender | None = None,
) -> FastAPI:
    settings = settings or Settings()
    engine = build_engine(settings.database_url, echo=settings.sql_echo)
    session_factory = build_session_factory(engine)
    sender = email_sender or build_email_sender(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.auto_create_tables:
            Base.metadata.create_all(engine)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="Omaiga Hub API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.email_sender = sender

    register_exception_handlers(app)

    app.include_router(auth.router)
    app.include_router(internal.router)
    app.include_router(games.router)

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
