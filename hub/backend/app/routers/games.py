from fastapi import APIRouter

from app.deps import DbDep
from app.schemas import GameOut
from app.services.games import list_public_games

router = APIRouter(prefix="/v1/games", tags=["games"])


@router.get("", response_model=list[GameOut])
def get_games(db: DbDep) -> list[GameOut]:
    return [
        GameOut(
            slug=game.slug,
            title=game.title,
            tagline=game.tagline,
            description=game.description,
            players=game.players,
            duration=game.duration,
            difficulty=game.difficulty,
            cover_url=game.cover_url,
            launch_url=game.launch_url,
            rules_url=game.rules_url,
            status=game.status,
        )
        for game in list_public_games(db)
    ]
