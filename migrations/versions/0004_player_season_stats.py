"""previous-season per-game averages (hardcoded seed)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-24 14:30:00
"""
from alembic import op
import sqlalchemy as sa

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'player_season_stats',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('athlete_id', sa.Integer(), nullable=False),
        sa.Column('season', sa.Integer(), nullable=False),
        sa.Column('gp', sa.Integer(), nullable=True),
        sa.Column('gs', sa.Integer(), nullable=True),
        sa.Column('avg', sa.JSON(), nullable=False),
        sa.Column('source', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['athlete_id'], ['athletes.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('athlete_id', 'season', name='uq_player_season_stats_athlete_season'),
    )
    op.create_index(op.f('ix_player_season_stats_athlete_id'), 'player_season_stats', ['athlete_id'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_player_season_stats_athlete_id'), table_name='player_season_stats')
    op.drop_table('player_season_stats')
