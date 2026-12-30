"""contact bot_paused_reason

Revision ID: d5f9b2e3a468
Revises: c4e8a1d2f357
Create Date: 2026-12-30 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'd5f9b2e3a468'
down_revision: Union[str, Sequence[str], None] = 'c4e8a1d2f357'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Chats paused before this keep a null reason until their next pause.
    op.add_column('contacts', sa.Column('bot_paused_reason', sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column('contacts', 'bot_paused_reason')
