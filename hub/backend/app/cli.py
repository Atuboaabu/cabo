import argparse
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import Base, build_engine, build_session_factory
from app.models import HubGame
from app.security import digest_service_key, generate_service_key
from app.utils import utcnow


def _session() -> Session:
    settings = Settings()
    engine = build_engine(settings.database_url, echo=settings.sql_echo)
    Base.metadata.create_all(engine)
    return build_session_factory(engine)()


def _print_key(slug: str, raw_key: str) -> None:
    print(f"service key for '{slug}' (store it now, it will not be shown again):")
    print(raw_key)


def _apply_metadata(game: HubGame, args: argparse.Namespace) -> None:
    for field in (
        "title",
        "tagline",
        "description",
        "players",
        "duration",
        "difficulty",
        "cover_url",
        "launch_url",
        "rules_url",
        "status",
    ):
        value = getattr(args, field, None)
        if value is not None:
            setattr(game, field, value)
    if getattr(args, "sort_order", None) is not None:
        game.sort_order = args.sort_order
    if getattr(args, "allowed_origin", None):
        game.allowed_return_origins = args.allowed_origin


def cmd_init_db(args: argparse.Namespace) -> None:
    db = _session()
    db.close()
    print("database schema is ready")


def _rotate_service_key(game: HubGame, settings: Settings) -> str:
    raw_key = generate_service_key()
    if game.service_key_digest:
        game.previous_service_key_digest = game.service_key_digest
        game.previous_service_key_expires_at = utcnow() + timedelta(
            seconds=settings.service_key_rotation_grace_seconds
        )
    game.service_key_digest = digest_service_key(raw_key)
    return raw_key


def cmd_register_game(args: argparse.Namespace) -> None:
    settings = Settings()
    db = _session()
    game = db.scalar(select(HubGame).where(HubGame.slug == args.slug))
    created = game is None

    if created:
        game = HubGame(slug=args.slug, title=args.title or args.slug)
        db.add(game)
    elif args.title:
        game.title = args.title

    _apply_metadata(game, args)

    raw_key = _rotate_service_key(game, settings) if created or args.rotate_key else None

    db.commit()
    print(f"game '{game.slug}' {'registered' if created else 'updated'}")
    if raw_key:
        _print_key(game.slug, raw_key)
    db.close()


def cmd_rotate_service_key(args: argparse.Namespace) -> None:
    settings = Settings()
    db = _session()
    game = db.scalar(select(HubGame).where(HubGame.slug == args.slug))
    if game is None:
        raise SystemExit(f"game '{args.slug}' does not exist")

    raw_key = _rotate_service_key(game, settings)
    db.commit()
    _print_key(game.slug, raw_key)
    print(
        "previous key stays valid for "
        f"{settings.service_key_rotation_grace_seconds}s"
    )
    db.close()


def cmd_list_games(args: argparse.Namespace) -> None:
    db = _session()
    for game in db.scalars(select(HubGame).order_by(HubGame.sort_order, HubGame.slug)):
        has_key = "yes" if game.service_key_digest else "no"
        print(
            f"{game.slug:20} {game.status:6} sort={game.sort_order:<3} key={has_key}"
        )
    db.close()


def _seed_game(
    db: Session,
    *,
    slug: str,
    title: str,
    status: str,
    sort_order: int,
    tagline: str,
    description: str,
    players: str,
    duration: str,
    difficulty: str,
    cover_url: str,
    launch_url: str | None,
    allowed_return_origins: list[str],
) -> None:
    if db.scalar(select(HubGame).where(HubGame.slug == slug)) is not None:
        print(f"game '{slug}' already exists, skipped")
        return

    raw_key = generate_service_key()
    db.add(
        HubGame(
            slug=slug,
            title=title,
            tagline=tagline,
            description=description,
            players=players,
            duration=duration,
            difficulty=difficulty,
            cover_url=cover_url,
            launch_url=launch_url,
            rules_url=None,
            status=status,
            sort_order=sort_order,
            allowed_return_origins=allowed_return_origins,
            service_key_digest=digest_service_key(raw_key),
        )
    )
    db.commit()
    print(f"game '{slug}' seeded")
    _print_key(slug, raw_key)


def cmd_seed_dev(args: argparse.Namespace) -> None:
    db = _session()

    _seed_game(
        db,
        slug="cabo",
        title="CABO",
        status="live",
        sort_order=1,
        tagline="记住你的牌，也赌对手忘了他自己的。",
        description="经典 CABO 的第二版规则：四张暗牌、记忆、换牌与 CABO 喊停。",
        players="2-4 人",
        duration="30-45 分钟",
        difficulty="轻度策略",
        cover_url="/assets/cabo-cover.jpg",
        launch_url="http://localhost:5173/",
        allowed_return_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    )
    _seed_game(
        db,
        slug="splendor",
        title="宝石商人",
        status="soon",
        sort_order=2,
        tagline="在文艺复兴的商路上收集宝石与名望。",
        description="引擎构筑经典：收集宝石筹码、购买发展卡，率先赢得 15 点声望。",
        players="2-4 人",
        duration="30 分钟",
        difficulty="入门策略",
        cover_url="/assets/splendor-cover.png",
        launch_url=None,
        allowed_return_origins=[],
    )
    db.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_db = subparsers.add_parser("init-db", help="create database tables")
    init_db.set_defaults(func=cmd_init_db)

    register = subparsers.add_parser(
        "register-game", help="register or update a game, issuing a service key"
    )
    register.add_argument("--slug", required=True)
    register.add_argument("--title")
    register.add_argument("--tagline")
    register.add_argument("--description")
    register.add_argument("--players")
    register.add_argument("--duration")
    register.add_argument("--difficulty")
    register.add_argument("--cover-url")
    register.add_argument("--launch-url")
    register.add_argument("--rules-url")
    register.add_argument("--status", choices=["live", "soon", "hidden"])
    register.add_argument("--sort-order", type=int)
    register.add_argument(
        "--allowed-origin",
        action="append",
        help="allowed return origin for this game, repeatable",
    )
    register.add_argument(
        "--rotate-key",
        action="store_true",
        help="issue a new service key for an existing game",
    )
    register.set_defaults(func=cmd_register_game)

    rotate = subparsers.add_parser(
        "rotate-service-key", help="issue a new service key for a game"
    )
    rotate.add_argument("--slug", required=True)
    rotate.set_defaults(func=cmd_rotate_service_key)

    list_games = subparsers.add_parser("list-games", help="list registered games")
    list_games.set_defaults(func=cmd_list_games)

    seed = subparsers.add_parser(
        "seed-dev", help="seed the local development catalog"
    )
    seed.set_defaults(func=cmd_seed_dev)

    return parser


def main() -> None:
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
