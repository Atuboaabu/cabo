"""add turn ability states and records

Revision ID: c4a1e9b7d2f3
Revises: ba89e48ad862
Create Date: 2026-11-30 11:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c4a1e9b7d2f3"
down_revision: Union[str, Sequence[str], None] = "ba89e48ad862"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column(
        "game_turns",
        "state",
        existing_type=sa.String(length=20),
        type_=sa.String(length=30),
        existing_nullable=False,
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
        "'AwaitingPlacement', 'AwaitingAbilityTarget', "
        "'AwaitingRevealConfirmation', 'Completed', 'Aborted')",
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
        "'AwaitingPlacement', 'AwaitingAbilityTarget', "
        "'AwaitingRevealConfirmation') AND ended_at IS NULL) "
        "OR "
        "(state IN ('Completed', 'Aborted') AND ended_at IS NOT NULL)",
    )

    op.create_table(
        "game_turn_abilities",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("game_turn_id", sa.UUID(), nullable=False),
        sa.Column("game_session_id", sa.UUID(), nullable=False),
        sa.Column("game_round_id", sa.UUID(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("ability_type", sa.String(length=10), nullable=False),
        sa.Column("source_card_id", sa.UUID(), nullable=False),
        sa.Column("decision_token", sa.UUID(), nullable=False),
        sa.Column(
            "ability_deadline_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column("target_card_id", sa.UUID(), nullable=True),
        sa.Column("secondary_target_card_id", sa.UUID(), nullable=True),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "ended_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "undone_at",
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
            "sequence >= 1",
            name="ck_game_turn_abilities_sequence_positive",
        ),
        sa.CheckConstraint(
            "ability_type IN ('Peek', 'Spy', 'Swap')",
            name="ck_game_turn_abilities_type_valid",
        ),
        sa.CheckConstraint(
            "secondary_target_card_id IS NULL OR ability_type = 'Swap'",
            name="ck_game_turn_abilities_secondary_only_swap",
        ),
        sa.CheckConstraint(
            "confirmed_at IS NULL OR target_card_id IS NOT NULL",
            name="ck_game_turn_abilities_confirmed_target_valid",
        ),
        sa.CheckConstraint(
            "ability_type <> 'Swap' OR confirmed_at IS NULL "
            "OR secondary_target_card_id IS NOT NULL",
            name="ck_game_turn_abilities_swap_secondary_valid",
        ),
        sa.CheckConstraint(
            "target_card_id IS NULL OR target_card_id <> source_card_id",
            name="ck_game_turn_abilities_target_distinct_from_source",
        ),
        sa.CheckConstraint(
            "secondary_target_card_id IS NULL "
            "OR secondary_target_card_id <> source_card_id",
            name="ck_game_turn_abilities_secondary_distinct_from_source",
        ),
        sa.CheckConstraint(
            "target_card_id IS NULL OR secondary_target_card_id IS NULL "
            "OR target_card_id <> secondary_target_card_id",
            name="ck_game_turn_abilities_targets_distinct",
        ),
        sa.CheckConstraint(
            "undone_at IS NULL OR ("
            "ability_type IN ('Peek', 'Spy') AND "
            "confirmed_at IS NULL AND ended_at IS NOT NULL"
            ")",
            name="ck_game_turn_abilities_undo_valid",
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
            ["source_card_id"],
            ["game_cards.id"],
        ),
        sa.ForeignKeyConstraint(
            ["target_card_id"],
            ["game_cards.id"],
        ),
        sa.ForeignKeyConstraint(
            ["secondary_target_card_id"],
            ["game_cards.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "game_turn_id",
            "sequence",
            name="uq_game_turn_abilities_turn_sequence",
        ),
        sa.UniqueConstraint(
            "decision_token",
            name="uq_game_turn_abilities_decision_token",
        ),
    )
    op.create_index(
        "uq_game_turn_abilities_active_game_turn_id",
        "game_turn_abilities",
        ["game_turn_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.create_index(
        "uq_game_turn_abilities_undone_game_turn_id",
        "game_turn_abilities",
        ["game_turn_id"],
        unique=True,
        postgresql_where=sa.text("undone_at IS NOT NULL"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    connection = op.get_bind()
    active_ability_turn_count = connection.execute(
        sa.text(
            """
            SELECT count(*)
            FROM game_turns
            WHERE state IN (
                'AwaitingAbilityTarget',
                'AwaitingRevealConfirmation'
            )
            """
        )
    ).scalar_one()
    if active_ability_turn_count != 0:
        raise RuntimeError(
            "Cannot downgrade while a Turn is awaiting an ability decision"
        )

    op.drop_table("game_turn_abilities")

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
    op.alter_column(
        "game_turns",
        "state",
        existing_type=sa.String(length=30),
        type_=sa.String(length=20),
        existing_nullable=False,
    )
