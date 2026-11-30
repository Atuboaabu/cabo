"""add game rounds and scope cards/turns to a round

Revision ID: a7c9e1f3b5d2
Revises: 5e4c63437c5a
Create Date: 2026-11-27 16:00:00.000000

Existing data contains one round per GameSession. The upgrade creates that
round and backfills game_cards/game_turns before removing the legacy
GameSession.phase and initial_peek_deadline_at columns.

Downgrade is only defined for the current one-round-per-game data. It maps
terminal round states back to the legacy Settling phase because the old schema
cannot represent FinalTurns, Completed, or Aborted as distinct round states.
"""

from datetime import datetime, timezone
from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa


revision: str = "a7c9e1f3b5d2"
down_revision: Union[str, Sequence[str], None] = "5e4c63437c5a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ROUND_STATE_TO_LEGACY_PHASE = {
    "InitialReveal": "InitialPeek",
    "Playing": "PlayerTurn",
    "FinalTurns": "PlayerTurn",
    "Settling": "Settling",
    "Completed": "Settling",
    "Aborted": "Settling",
}


def _round_state_for_existing_game(
    game_state: str,
    game_phase: str,
) -> str:
    if game_state == "Aborted":
        return "Aborted"
    if game_state == "Finished":
        return "Completed"
    if game_phase == "InitialPeek":
        return "InitialReveal"
    if game_phase == "PlayerTurn":
        return "Playing"
    if game_phase == "Settling":
        return "Settling"
    raise RuntimeError(
        f"Cannot migrate GameSession state={game_state!r} phase={game_phase!r}"
    )


def _first_player_id(
    connection: sa.Connection,
    game_session_id: uuid.UUID,
) -> uuid.UUID | None:
    first_turn_player_id = connection.execute(
        sa.text(
            """
            SELECT game_player_id
            FROM game_turns
            WHERE game_session_id = :game_session_id
            ORDER BY turn_number
            LIMIT 1
            """
        ),
        {"game_session_id": game_session_id},
    ).scalar_one_or_none()
    if first_turn_player_id is not None:
        return first_turn_player_id

    return connection.execute(
        sa.text(
            """
            SELECT id
            FROM game_players
            WHERE game_session_id = :game_session_id
            ORDER BY seat_index
            LIMIT 1
            """
        ),
        {"game_session_id": game_session_id},
    ).scalar_one_or_none()


def upgrade() -> None:
    op.create_table(
        "game_rounds",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("game_session_id", sa.UUID(), nullable=False),
        sa.Column("round_number", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("starting_game_player_id", sa.UUID(), nullable=True),
        sa.Column(
            "initial_peek_deadline_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "round_number >= 1",
            name="ck_game_rounds_round_number_positive",
        ),
        sa.CheckConstraint(
            "state IN ('InitialReveal', 'Playing', 'FinalTurns', "
            "'Settling', 'Completed', 'Aborted')",
            name="ck_game_rounds_state_inrange",
        ),
        sa.CheckConstraint(
            "(state IN ('InitialReveal', 'Playing', 'FinalTurns', 'Settling') "
            "AND ended_at IS NULL) OR "
            "(state IN ('Completed', 'Aborted') AND ended_at IS NOT NULL)",
            name="ck_game_rounds_state_valid",
        ),
        sa.CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at",
            name="ck_game_rounds_timestamp_valid",
        ),
        sa.CheckConstraint(
            "state IN ('InitialReveal', 'Aborted') "
            "OR starting_game_player_id IS NOT NULL",
            name="ck_game_rounds_starting_player_valid",
        ),
        sa.ForeignKeyConstraint(
            ["game_session_id"],
            ["game_sessions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["starting_game_player_id"],
            ["game_players.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "game_session_id",
            "round_number",
            name="uq_game_rounds_game_session_id_round_number",
        ),
    )
    op.create_index(
        "uq_game_rounds_active_game_session_id",
        "game_rounds",
        ["game_session_id"],
        unique=True,
        postgresql_where=sa.text(
            "state IN ('InitialReveal', 'Playing', 'FinalTurns', 'Settling')"
        ),
    )

    op.add_column(
        "game_cards",
        sa.Column("game_round_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "game_turns",
        sa.Column("game_round_id", sa.UUID(), nullable=True),
    )

    connection = op.get_bind()
    now = datetime.now(timezone.utc)
    game_rows = connection.execute(
        sa.text(
            """
            SELECT id, state, phase, started_at, created_at, ended_at,
                   initial_peek_deadline_at
            FROM game_sessions
            ORDER BY id
            """
        )
    ).mappings().all()

    for game_row in game_rows:
        game_session_id = game_row["id"]
        round_state = _round_state_for_existing_game(
            game_row["state"],
            game_row["phase"],
        )
        starting_game_player_id = None
        if round_state != "InitialReveal":
            starting_game_player_id = _first_player_id(
                connection,
                game_session_id,
            )
            if (
                round_state != "Aborted"
                and starting_game_player_id is None
            ):
                raise RuntimeError(
                    "Cannot migrate a non-InitialReveal round without a player"
                )

        ended_at = None
        if round_state in ("Completed", "Aborted"):
            ended_at = game_row["ended_at"] or now

        round_id = uuid.uuid4()
        connection.execute(
            sa.text(
                """
                INSERT INTO game_rounds (
                    id, game_session_id, round_number, state,
                    starting_game_player_id, initial_peek_deadline_at,
                    started_at, ended_at
                )
                VALUES (
                    :id, :game_session_id, 1, :state,
                    :starting_game_player_id, :initial_peek_deadline_at,
                    :started_at, :ended_at
                )
                """
            ),
            {
                "id": round_id,
                "game_session_id": game_session_id,
                "state": round_state,
                "starting_game_player_id": starting_game_player_id,
                "initial_peek_deadline_at": game_row[
                    "initial_peek_deadline_at"
                ],
                "started_at": game_row["started_at"] or game_row["created_at"] or now,
                "ended_at": ended_at,
            },
        )
        connection.execute(
            sa.text(
                """
                UPDATE game_cards
                SET game_round_id = :round_id
                WHERE game_session_id = :game_session_id
                """
            ),
            {
                "round_id": round_id,
                "game_session_id": game_session_id,
            },
        )
        connection.execute(
            sa.text(
                """
                UPDATE game_turns
                SET game_round_id = :round_id
                WHERE game_session_id = :game_session_id
                """
            ),
            {
                "round_id": round_id,
                "game_session_id": game_session_id,
            },
        )

    orphan_card_count = connection.execute(
        sa.text(
            """
            SELECT count(*)
            FROM game_cards
            WHERE game_round_id IS NULL
            """
        )
    ).scalar_one()
    orphan_turn_count = connection.execute(
        sa.text(
            """
            SELECT count(*)
            FROM game_turns
            WHERE game_round_id IS NULL
            """
        )
    ).scalar_one()
    if orphan_card_count != 0 or orphan_turn_count != 0:
        raise RuntimeError("Game cards or turns were not assigned to a round")

    op.alter_column("game_cards", "game_round_id", nullable=False)
    op.alter_column("game_turns", "game_round_id", nullable=False)
    op.create_foreign_key(
        "fk_game_cards_game_round_id",
        "game_cards",
        "game_rounds",
        ["game_round_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_game_turns_game_round_id",
        "game_turns",
        "game_rounds",
        ["game_round_id"],
        ["id"],
    )

    op.drop_constraint(
        "ck_game_sessions_phase",
        "game_sessions",
        type_="check",
    )
    op.drop_column("game_sessions", "phase")
    op.drop_column("game_sessions", "initial_peek_deadline_at")


def downgrade() -> None:
    connection = op.get_bind()
    multi_round_game = connection.execute(
        sa.text(
            """
            SELECT game_session_id
            FROM game_rounds
            GROUP BY game_session_id
            HAVING count(*) > 1
            LIMIT 1
            """
        )
    ).scalar_one_or_none()
    if multi_round_game is not None:
        raise RuntimeError(
            "Cannot downgrade data that contains more than one round per game"
        )

    op.add_column(
        "game_sessions",
        sa.Column("phase", sa.String(length=20), nullable=True),
    )
    op.add_column(
        "game_sessions",
        sa.Column(
            "initial_peek_deadline_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    round_rows = connection.execute(
        sa.text(
            """
            SELECT game_session_id, state, initial_peek_deadline_at
            FROM game_rounds
            """
        )
    ).mappings().all()
    for round_row in round_rows:
        legacy_phase = ROUND_STATE_TO_LEGACY_PHASE.get(round_row["state"])
        if legacy_phase is None:
            raise RuntimeError(
                f"Cannot downgrade unknown round state {round_row['state']!r}"
            )
        connection.execute(
            sa.text(
                """
                UPDATE game_sessions
                SET phase = :phase,
                    initial_peek_deadline_at = :initial_peek_deadline_at
                WHERE id = :game_session_id
                """
            ),
            {
                "phase": legacy_phase,
                "initial_peek_deadline_at": round_row[
                    "initial_peek_deadline_at"
                ],
                "game_session_id": round_row["game_session_id"],
            },
        )

    op.alter_column("game_sessions", "phase", nullable=False)
    op.create_check_constraint(
        "ck_game_sessions_phase",
        "game_sessions",
        "phase IN ('InitialPeek', 'PlayerTurn', 'Settling')",
    )

    op.drop_constraint(
        "fk_game_cards_game_round_id",
        "game_cards",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_game_turns_game_round_id",
        "game_turns",
        type_="foreignkey",
    )
    op.drop_column("game_cards", "game_round_id")
    op.drop_column("game_turns", "game_round_id")
    op.drop_index(
        "uq_game_rounds_active_game_session_id",
        table_name="game_rounds",
    )
    op.drop_table("game_rounds")