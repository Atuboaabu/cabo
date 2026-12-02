"""add room all offline pause marker

Revision ID: a9c4f7e2b1d3
Revises: b8d4e2f61a37
Create Date: 2026-12-02 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a9c4f7e2b1d3'
down_revision: Union[str, Sequence[str], None] = 'b8d4e2f61a37'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'rooms',
        sa.Column(
            'all_offline_since',
            sa.DateTime(timezone=True),
            nullable=True
        )
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('rooms', 'all_offline_since')
