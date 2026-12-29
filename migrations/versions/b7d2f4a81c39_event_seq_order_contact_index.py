"""event delivery order column, orders.contact_id index

Revision ID: b7d2f4a81c39
Revises: a1c3e5f70b21
Create Date: 2026-12-29 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b7d2f4a81c39'
down_revision: Union[str, Sequence[str], None] = 'a1c3e5f70b21'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Postgres numbers existing rows when an identity column is added; their relative order is arbitrary,
    # which only matters for events still pending at upgrade time.
    op.add_column('events', sa.Column('seq', sa.BigInteger(), sa.Identity(always=False), nullable=False))
    op.create_unique_constraint('events_seq_key', 'events', ['seq'])
    op.create_index(op.f('ix_orders_contact_id'), 'orders', ['contact_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_orders_contact_id'), table_name='orders')
    op.drop_constraint('events_seq_key', 'events', type_='unique')
    op.drop_column('events', 'seq')
