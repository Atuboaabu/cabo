"""add round intermission state

Revision ID: f2b6d81c4e9a
Revises: d9f2a4c6b1e8
Create Date: 2026-12-01 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f2b6d81c4e9a"
down_revision: Union[str, Sequence[str], None] = "d9f2a4c6b1e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ACTIVE_ROUND_STATE_SQL = (
    "state IN ('RoundIntermission', 'InitialReveal', 'Playing', "
    "'FinalTurns', 'Settling')"
)


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "game_players",
        sa.Column(
            "next_round_ready",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "game_rounds",
        sa.Column(
            "ready_deadline_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    op.drop_constraint(
        "ck_game_rounds_state_inrange",
        "game_rounds",
        type_="check",
    )
    op.create_check_constraint(
        "ck_game_rounds_state_inrange",
        "game_rounds",
        "state IN ('RoundIntermission', 'InitialReveal', 'Playing', "
        "'FinalTurns', 'Settling', 'Completed', 'Aborted')",
    )

    op.drop_constraint(
        "ck_game_rounds_state_valid",
        "game_rounds",
        type_="check",
    )
    op.create_check_constraint(
        "ck_game_rounds_state_valid",
        "game_rounds",
        "(state IN ('RoundIntermission', 'InitialReveal', 'Playing', "
        "'FinalTurns', 'Settling') "
        "AND ended_at IS NULL) OR "
        "(state IN ('Completed', 'Aborted') AND ended_at IS NOT NULL)",
    )

    op.create_check_constraint(
        "ck_game_rounds_ready_deadline_valid",
        "game_rounds",
        "(state = 'RoundIntermission' AND ready_deadline_at IS NOT NULL) "
        "OR (state <> 'RoundIntermission' AND ready_deadline_at IS NULL)",
    )

    op.drop_index(
        "uq_game_rounds_active_game_session_id",
        table_name="game_rounds",
    )
    op.create_index(
        "uq_game_rounds_active_game_session_id",
        "game_rounds",
        ["game_session_id"],
        unique=True,
        postgresql_where=sa.text(ACTIVE_ROUND_STATE_SQL),
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Rounds still waiting for the next round cannot exist without the new state.
    op.execute(
        sa.text(
            "UPDATE game_rounds SET state = 'Aborted', ended_at = now(), "
            "ready_deadline_at = NULL WHERE state = 'RoundIntermission'"
        )
    )

    op.drop_index(
        "uq_game_rounds_active_game_session_id",
        table_name="game_rounds",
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

    op.drop_constraint(
        "ck_game_rounds_ready_deadline_valid",
        "game_rounds",
        type_="check",
    )

    op.drop_constraint(
        "ck_game_rounds_state_valid",
        "game_rounds",
        type_="check",
    )
    op.create_check_constraint(
        "ck_game_rounds_state_valid",
        "game_rounds",
        "(state IN ('InitialReveal', 'Playing', 'FinalTurns', 'Settling') "
        "AND ended_at IS NULL) OR "
        "(state IN ('Completed', 'Aborted') AND ended_at IS NOT NULL)",
    )

    op.drop_constraint(
        "ck_game_rounds_state_inrange",
        "game_rounds",
        type_="check",
    )
    op.create_check_constraint(
        "ck_game_rounds_state_inrange",
        "game_rounds",
        "state IN ('InitialReveal', 'Playing', 'FinalTurns', "
        "'Settling', 'Completed', 'Aborted')",
    )

    op.drop_column("game_rounds", "ready_deadline_at")
    op.drop_column("game_players", "next_round_ready")
