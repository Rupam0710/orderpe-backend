"""buyer auth (otps, sessions), order status history, contacts.phone index

Revision ID: c4e8a1d2f357
Revises: b7d2f4a81c39
Create Date: 2026-12-29 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c4e8a1d2f357'
down_revision: Union[str, Sequence[str], None] = 'b7d2f4a81c39'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INITIAL = "CASE WHEN payment_method = 'cod' THEN 'confirmed' ELSE 'awaiting_payment' END"


def upgrade() -> None:
    op.create_table('order_status_history',
                    sa.Column('id', sa.Integer(), nullable=False),
                    sa.Column('order_id', sa.Integer(), nullable=False),
                    sa.Column('status', sa.String(length=20), nullable=False),
                    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
                    sa.ForeignKeyConstraint(['order_id'], ['orders.id'], ondelete='CASCADE'),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_order_status_history_order', 'order_status_history', ['order_id', 'id'], unique=False)
    # Older history may already be pruned from the outbox: keep what the order row still knows, placed then current.
    op.execute(f"INSERT INTO order_status_history (order_id, status, at) SELECT id, {INITIAL}, created_at FROM orders ORDER BY id")
    op.execute(f"INSERT INTO order_status_history (order_id, status, at) SELECT id, status, updated_at FROM orders WHERE status <> {INITIAL} ORDER BY id")

    op.create_table('buyer_otps',
                    sa.Column('id', sa.Integer(), nullable=False),
                    sa.Column('phone', sa.String(length=20), nullable=False),
                    sa.Column('code_hash', sa.String(length=64), nullable=False),
                    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('attempts', sa.Integer(), nullable=False),
                    sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
                    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_buyer_otps_phone', 'buyer_otps', ['phone', 'created_at'], unique=False)
    op.create_table('buyer_sessions',
                    sa.Column('token_hash', sa.String(length=64), nullable=False),
                    sa.Column('phone', sa.String(length=20), nullable=False),
                    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=False),
                    sa.PrimaryKeyConstraint('token_hash'))
    op.create_index(op.f('ix_contacts_phone'), 'contacts', ['phone'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_contacts_phone'), table_name='contacts')
    op.drop_table('buyer_sessions')
    op.drop_index('ix_buyer_otps_phone', table_name='buyer_otps')
    op.drop_table('buyer_otps')
    op.drop_index('ix_order_status_history_order', table_name='order_status_history')
    op.drop_table('order_status_history')
