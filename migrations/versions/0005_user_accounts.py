"""username + password accounts for multi-user mode

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-28 12:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'user_accounts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('manager_id', sa.Integer(), nullable=False),
        sa.Column('username', sa.Text(), nullable=False),
        sa.Column('password_hash', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['manager_id'], ['managers.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('manager_id', name='uq_user_accounts_manager'),
        sa.UniqueConstraint('username', name='uq_user_accounts_username'),
    )


def downgrade():
    op.drop_table('user_accounts')
