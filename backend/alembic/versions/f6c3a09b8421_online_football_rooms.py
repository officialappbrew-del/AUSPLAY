"""add server-authoritative online football rooms

Revision ID: f6c3a09b8421
Revises: d5e7a1b9c402
Create Date: 2026-12-14 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f6c3a09b8421"
down_revision: Union[str, Sequence[str], None] = "d5e7a1b9c402"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "football_games",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("room_id", sa.Integer(), nullable=False),
        sa.Column("home_player_id", sa.Integer(), nullable=False),
        sa.Column("away_player_id", sa.Integer(), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["away_player_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["home_player_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["room_id"], ["practice_rooms.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("room_id"),
    )
    op.create_index(
        "ix_football_games_finished_updated_at",
        "football_games",
        ["updated_at"],
        unique=False,
        postgresql_where=sa.text("status = 'finished'"),
        sqlite_where=sa.text("status = 'finished'"),
    )
    op.create_table(
        "football_game_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["game_id"], ["football_games.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("game_id", "sequence"),
    )
    op.create_index(
        "ix_football_game_events_game_id",
        "football_game_events",
        ["game_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_football_game_events_game_id", table_name="football_game_events")
    op.drop_table("football_game_events")
    op.drop_index("ix_football_games_finished_updated_at", table_name="football_games")
    op.drop_table("football_games")
