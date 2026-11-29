"""make practice rooms private by default and add invitations

Revision ID: 6d91a4c73e2b
Revises: 9c4a71e2b603
Create Date: 2026-11-29 16:47:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "6d91a4c73e2b"
down_revision: Union[str, Sequence[str], None] = "9c4a71e2b603"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "practice_rooms",
        sa.Column("is_public", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_table(
        "practice_room_invitations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("room_id", sa.Integer(), nullable=False),
        sa.Column("invited_by_user_id", sa.Integer(), nullable=False),
        sa.Column("invited_user_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["invited_by_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["invited_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["room_id"], ["practice_rooms.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("room_id", "invited_user_id"),
    )
    op.create_index(
        op.f("ix_practice_room_invitations_room_id"),
        "practice_room_invitations",
        ["room_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_practice_room_invitations_invited_by_user_id"),
        "practice_room_invitations",
        ["invited_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_practice_room_invitations_invited_user_id"),
        "practice_room_invitations",
        ["invited_user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_practice_room_invitations_invited_user_id"),
        table_name="practice_room_invitations",
    )
    op.drop_index(
        op.f("ix_practice_room_invitations_invited_by_user_id"),
        table_name="practice_room_invitations",
    )
    op.drop_index(
        op.f("ix_practice_room_invitations_room_id"),
        table_name="practice_room_invitations",
    )
    op.drop_table("practice_room_invitations")
    op.drop_column("practice_rooms", "is_public")
