"""add round settlement and scores

Revision ID: d9f2a4c6b1e8
Revises: c4a1e9b7d2f3
Create Date: 2026-11-30 14:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "d9f2a4c6b1e8"
down_revision: Union[str, Sequence[str], None] = "c4a1e9b7d2f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint(
        "ck_game_sessions_state",
        "game_sessions",
        type_="check",
    )
    op.execute(
        sa.text(
            "UPDATE game_sessions SET state = 'Completed' "
            "WHERE state = 'Finished'"
        )
    )
    op.create_check_constraint(
        "ck_game_sessions_state",
        "game_sessions",
        "state IN ('Starting', 'Playing', 'Completed', 'Aborted')",
    )

    op.add_column(
        "game_players",
        sa.Column(
            "game_total",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "game_players",
        sa.Column(
            "score_reset_used",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_game_players_game_total_nonnegative",
        "game_players",
        "game_total >= 0",
    )

    op.add_column(
        "game_rounds",
        sa.Column(
            "cabo_caller_game_player_id",
            sa.UUID(),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        "fk_game_rounds_cabo_caller_game_player_id",
        "game_rounds",
        "game_players",
        ["cabo_caller_game_player_id"],
        ["id"],
    )
    op.create_check_constraint(
        "ck_game_rounds_final_turns_caller_valid",
        "game_rounds",
        "state <> 'FinalTurns' OR cabo_caller_game_player_id IS NOT NULL",
    )

    op.add_column(
        "game_turns",
        sa.Column(
            "is_final_turn",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )

    op.create_table(
        "game_round_results",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("game_session_id", sa.UUID(), nullable=False),
        sa.Column("game_round_id", sa.UUID(), nullable=False),
        sa.Column("game_player_id", sa.UUID(), nullable=False),
        sa.Column("hand_sum", sa.Integer(), nullable=False),
        sa.Column("round_score", sa.Integer(), nullable=False),
        sa.Column(
            "extra_penalty_points",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "is_cabo_caller",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("cabo_success", sa.Boolean(), nullable=True),
        sa.Column(
            "is_kamikaze",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("game_total_after", sa.Integer(), nullable=False),
        sa.Column(
            "reset_applied",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "final_hand_values",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "hand_sum >= 0",
            name="ck_game_round_results_hand_sum_nonnegative",
        ),
        sa.CheckConstraint(
            "round_score >= 0",
            name="ck_game_round_results_round_score_nonnegative",
        ),
        sa.CheckConstraint(
            "extra_penalty_points >= 0",
            name="ck_game_round_results_extra_penalty_nonnegative",
        ),
        sa.CheckConstraint(
            "game_total_after >= 0",
            name="ck_game_round_results_game_total_nonnegative",
        ),
        sa.CheckConstraint(
            "cabo_success IS NULL OR is_cabo_caller",
            name="ck_game_round_results_cabo_caller_valid",
        ),
        sa.ForeignKeyConstraint(
            ["game_session_id"],
            ["game_sessions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["game_round_id"],
            ["game_rounds.id"],
        ),
        sa.ForeignKeyConstraint(
            ["game_player_id"],
            ["game_players.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "game_round_id",
            "game_player_id",
            name="uq_game_round_results_round_player",
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    connection = op.get_bind()
    active_final_turn_count = connection.execute(
        sa.text(
            """
            SELECT count(*)
            FROM game_rounds
            WHERE state IN ('FinalTurns', 'Settling')
            """
        )
    ).scalar_one()
    if active_final_turn_count != 0:
        raise RuntimeError(
            "Cannot downgrade while a Round is in FinalTurns or Settling"
        )

    op.drop_table("game_round_results")

    op.drop_column("game_turns", "is_final_turn")

    op.drop_constraint(
        "ck_game_rounds_final_turns_caller_valid",
        "game_rounds",
        type_="check",
    )
    op.drop_constraint(
        "fk_game_rounds_cabo_caller_game_player_id",
        "game_rounds",
        type_="foreignkey",
    )
    op.drop_column("game_rounds", "cabo_caller_game_player_id")

    op.drop_constraint(
        "ck_game_players_game_total_nonnegative",
        "game_players",
        type_="check",
    )
    op.drop_column("game_players", "score_reset_used")
    op.drop_column("game_players", "game_total")

    op.drop_constraint(
        "ck_game_sessions_state",
        "game_sessions",
        type_="check",
    )
    op.execute(
        sa.text(
            "UPDATE game_sessions SET state = 'Finished' "
            "WHERE state = 'Completed'"
        )
    )
    op.create_check_constraint(
        "ck_game_sessions_state",
        "game_sessions",
        "state IN ('Starting', 'Playing', 'Finished', 'Aborted')",
    )
