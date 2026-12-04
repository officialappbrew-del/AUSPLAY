"""add anonymous solo games and site analytics

Revision ID: d5e7a1b9c402
Revises: c8a9d12f34e5
Create Date: 2026-12-04 05:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d5e7a1b9c402"
down_revision: Union[str, Sequence[str], None] = "c8a9d12f34e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "guest_solo_game_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("access_token_digest", sa.String(length=64), nullable=False),
        sa.Column("game_id", sa.String(length=24), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("difficulty", sa.String(length=16), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("access_token_digest"),
    )
    op.create_index(
        "ix_guest_solo_game_sessions_game_id",
        "guest_solo_game_sessions",
        ["game_id"],
    )
    op.create_table(
        "site_visitors",
        sa.Column("visitor_hash", sa.String(length=64), nullable=False),
        sa.Column("first_visit_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_visit_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("page_views", sa.Integer(), server_default="1", nullable=False),
        sa.PrimaryKeyConstraint("visitor_hash"),
    )
    op.create_table(
        "site_game_presence",
        sa.Column("presence_hash", sa.String(length=64), nullable=False),
        sa.Column("visitor_hash", sa.String(length=64), nullable=False),
        sa.Column("game_id", sa.String(length=24), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("presence_hash"),
    )
    op.create_index(
        "ix_site_game_presence_visitor_hash",
        "site_game_presence",
        ["visitor_hash"],
    )


def downgrade() -> None:
    op.drop_table("site_game_presence")
    op.drop_table("site_visitors")
    op.drop_index(
        "ix_guest_solo_game_sessions_game_id",
        table_name="guest_solo_game_sessions",
    )
    op.drop_table("guest_solo_game_sessions")
