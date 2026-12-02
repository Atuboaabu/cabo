"""hub identity mapping and removal of local auth storage

Revision ID: b8d4e2f61a37
Revises: f2b6d81c4e9a
Create Date: 2026-12-01 17:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b8d4e2f61a37'
down_revision: Union[str, Sequence[str], None] = 'f2b6d81c4e9a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'user_accounts',
        sa.Column('hub_user_id', sa.UUID(), nullable=True)
    )
    op.create_unique_constraint(
        'uq_user_accounts_hub_user_id',
        'user_accounts',
        ['hub_user_id']
    )

    # Local registration/login/session storage is owned by the Hub now.
    op.drop_table('auth_sessions')
    op.drop_table('email_verification_codes')
    op.drop_table('login_rate_limits')

    op.drop_column('user_accounts', 'email')
    op.drop_column('user_accounts', 'normalized_email')
    op.drop_column('user_accounts', 'hashed_password')


def downgrade() -> None:
    """Downgrade schema.

    Best effort: legacy accounts cannot be restored, so the re-added columns
    are nullable. The dropped auth tables are recreated empty.
    """
    op.add_column(
        'user_accounts',
        sa.Column('email', sa.String(length=100), nullable=True)
    )
    op.add_column(
        'user_accounts',
        sa.Column('normalized_email', sa.String(length=100), nullable=True)
    )
    op.add_column(
        'user_accounts',
        sa.Column('hashed_password', sa.String(), nullable=True)
    )
    op.create_unique_constraint(
        'user_accounts_normalized_email_key',
        'user_accounts',
        ['normalized_email']
    )
    op.drop_constraint(
        'uq_user_accounts_hub_user_id',
        'user_accounts',
        type_='unique'
    )
    op.drop_column('user_accounts', 'hub_user_id')

    op.create_table(
        'login_rate_limits',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('scope', sa.String(length=20), nullable=False),
        sa.Column('subject_digest', sa.String(length=64), nullable=False),
        sa.Column('window_started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('attempt_count', sa.Integer(), nullable=False),
        sa.CheckConstraint(
            'attempt_count>=0',
            name='ck_login_rate_limits_attempt_count_nonnegative'
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'scope',
            'subject_digest',
            name='uq_login_rate_limits_scope_subject_digest'
        )
    )

    op.create_table(
        'email_verification_codes',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('normalized_email', sa.String(length=100), nullable=False),
        sa.Column('code_digest', sa.String(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('attempt_count', sa.Integer(), nullable=False),
        sa.Column('last_issued_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            'attempt_count >= 0',
            name='ck_email_verification_codes_attempt_count_nonnegative'
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('normalized_email')
    )

    op.create_table(
        'auth_sessions',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('account_id', sa.UUID(), nullable=False),
        sa.Column('token_digest', sa.String(), nullable=False),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False
        ),
        sa.Column('last_activity_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('idle_expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('absolute_expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['account_id'], ['user_accounts.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_digest')
    )
    op.create_index(
        op.f('ix_auth_sessions_account_id'),
        'auth_sessions',
        ['account_id'],
        unique=False
    )
