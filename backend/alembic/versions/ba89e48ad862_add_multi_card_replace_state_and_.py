"""add multi card replace state and persistence

Revision ID: ba89e48ad862
Revises: a7c9e1f3b5d2
Create Date: 2026-11-30 09:55:42.828475

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'ba89e48ad862'
down_revision: Union[str, Sequence[str], None] = 'a7c9e1f3b5d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "game_turns",
        sa.Column(
            "extra_penalty_points",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_game_turns_extra_penalty_points_nonnegative",
        "game_turns",
        "extra_penalty_points >= 0",
    )

    op.drop_constraint(
        "ck_game_turns_state_inrange",
        "game_turns",
        type_="check",
    )
    op.create_check_constraint(
        "ck_game_turns_state_inrange",
        "game_turns",
        "state IN ('AwaitingAction', 'AwaitingCardDecision', "
        "'AwaitingPlacement', 'Completed', 'Aborted')",
    )
    op.drop_constraint(
        "ck_game_turns_state_valid",
        "game_turns",
        type_="check",
    )
    op.create_check_constraint(
        "ck_game_turns_state_valid",
        "game_turns",
        "(state IN ('AwaitingAction', 'AwaitingCardDecision', "
        "'AwaitingPlacement') AND ended_at IS NULL) "
        "OR "
        "(state IN ('Completed', 'Aborted') AND ended_at IS NOT NULL)",
    )
    op.drop_constraint(
        "ck_game_turns_main_card_info_notnull_in_awaitingcarddecision",
        "game_turns",
        type_="check",
    )
    op.create_check_constraint(
        "ck_game_turns_main_card_info_notnull_in_awaitingcarddecision",
        "game_turns",
        "(state IN ('AwaitingCardDecision', 'AwaitingPlacement') AND "
        "main_card_id IS NOT NULL AND "
        "main_card_source IS NOT NULL) OR "
        "(state NOT IN ('AwaitingCardDecision', 'AwaitingPlacement'))",
    )

    op.create_table(
        "game_turn_replaces",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("game_turn_id", sa.UUID(), nullable=False),
        sa.Column("game_session_id", sa.UUID(), nullable=False),
        sa.Column("game_round_id", sa.UUID(), nullable=False),
        sa.Column("main_card_id", sa.UUID(), nullable=False),
        sa.Column("penalty_card_id", sa.UUID(), nullable=True),
        sa.Column(
            "selected_card_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("new_card_position", sa.Integer(), nullable=True),
        sa.Column("main_card_side", sa.String(length=10), nullable=True),
        sa.Column("penalty_card_side", sa.String(length=10), nullable=True),
        sa.Column("decision_token", sa.UUID(), nullable=False),
        sa.Column(
            "committed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "outcome IN ('Success', 'Mismatch')",
            name="ck_game_turn_replaces_outcome_valid",
        ),
        sa.CheckConstraint(
            "jsonb_array_length(selected_card_ids) >= 2 AND "
            "jsonb_array_length(selected_card_ids) <= 4",
            name="ck_game_turn_replaces_selected_count",
        ),
        sa.CheckConstraint(
            "new_card_position IS NULL OR new_card_position >= 0",
            name="ck_game_turn_replaces_new_position_nonnegative",
        ),
        sa.CheckConstraint(
            "main_card_side IS NULL OR main_card_side IN ('Left', 'Right')",
            name="ck_game_turn_replaces_main_side_valid",
        ),
        sa.CheckConstraint(
            "penalty_card_side IS NULL OR "
            "penalty_card_side IN ('Left', 'Right')",
            name="ck_game_turn_replaces_penalty_side_valid",
        ),
        sa.CheckConstraint(
            "penalty_card_id IS NULL OR penalty_card_id <> main_card_id",
            name="ck_game_turn_replaces_penalty_distinct",
        ),
        sa.ForeignKeyConstraint(
            ["game_turn_id"],
            ["game_turns.id"],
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
            ["main_card_id"],
            ["game_cards.id"],
        ),
        sa.ForeignKeyConstraint(
            ["penalty_card_id"],
            ["game_cards.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "game_turn_id",
            name="uq_game_turn_replaces_game_turn_id",
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    connection = op.get_bind()
    awaiting_placement_count = connection.execute(
        sa.text(
            """
            SELECT count(*)
            FROM game_turns
            WHERE state = 'AwaitingPlacement'
            """
        )
    ).scalar_one()
    if awaiting_placement_count != 0:
        raise RuntimeError(
            "Cannot downgrade while a Turn is awaiting replacement placement"
        )

    op.drop_table("game_turn_replaces")

    op.drop_constraint(
        "ck_game_turns_main_card_info_notnull_in_awaitingcarddecision",
        "game_turns",
        type_="check",
    )
    op.create_check_constraint(
        "ck_game_turns_main_card_info_notnull_in_awaitingcarddecision",
        "game_turns",
        "(state = 'AwaitingCardDecision' AND "
        "main_card_id IS NOT NULL AND "
        "main_card_source IS NOT NULL) OR "
        "(state <> 'AwaitingCardDecision')",
    )
    op.drop_constraint(
        "ck_game_turns_state_valid",
        "game_turns",
        type_="check",
    )
    op.create_check_constraint(
        "ck_game_turns_state_valid",
        "game_turns",
        "(state IN ('AwaitingAction', 'AwaitingCardDecision') "
        "AND ended_at IS NULL) OR "
        "(state IN ('Completed', 'Aborted') "
        "AND ended_at IS NOT NULL)",
    )
    op.drop_constraint(
        "ck_game_turns_state_inrange",
        "game_turns",
        type_="check",
    )
    op.create_check_constraint(
        "ck_game_turns_state_inrange",
        "game_turns",
        "state IN ('AwaitingAction', 'AwaitingCardDecision', "
        "'Completed', 'Aborted')",
    )
    op.drop_constraint(
        "ck_game_turns_extra_penalty_points_nonnegative",
        "game_turns",
        type_="check",
    )
    op.drop_column("game_turns", "extra_penalty_points")
