"""support rematches in practice rooms

Revision ID: 41d8e6a90c2b
Revises: ee71b40a6293
Create Date: 2026-12-01 19:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "41d8e6a90c2b"
down_revision: Union[str, Sequence[str], None] = "ee71b40a6293"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    room_columns = {column["name"] for column in inspector.get_columns("practice_rooms")}
    if "game_round" not in room_columns:
        op.add_column(
            "practice_rooms",
            sa.Column("game_round", sa.Integer(), server_default="1", nullable=False),
        )
    if "game_restart" not in room_columns:
        op.add_column(
            "practice_rooms",
            sa.Column("game_restart", sa.JSON(), nullable=True),
        )

    if not inspector.has_table("practice_match_round_settlements"):
        op.create_table(
            "practice_match_round_settlements",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("room_id", sa.Integer(), nullable=False),
            sa.Column("round_number", sa.Integer(), nullable=False),
            sa.Column("total_pot_kobo", sa.Integer(), nullable=False),
            sa.Column("commission_kobo", sa.Integer(), server_default="0", nullable=False),
            sa.Column("status", sa.String(length=16), server_default="settled", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["room_id"], ["practice_rooms.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("room_id", "round_number"),
        )
        op.create_index(
            "ix_practice_match_round_settlements_room_id",
            "practice_match_round_settlements",
            ["room_id"],
        )

        if inspector.has_table("practice_match_settlements"):
            op.execute(
                sa.text(
                    """
                    INSERT INTO practice_match_round_settlements (
                        room_id, round_number, total_pot_kobo, commission_kobo,
                        status, created_at
                    )
                    SELECT room_id, 1, total_pot_kobo, commission_kobo, status, created_at
                    FROM practice_match_settlements
                    """
                )
            )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("practice_match_round_settlements"):
        op.drop_index(
            "ix_practice_match_round_settlements_room_id",
            table_name="practice_match_round_settlements",
        )
        op.drop_table("practice_match_round_settlements")

    room_columns = {column["name"] for column in inspector.get_columns("practice_rooms")}
    columns_to_drop = [
        column for column in ("game_restart", "game_round") if column in room_columns
    ]
    if columns_to_drop:
        with op.batch_alter_table("practice_rooms") as batch_op:
            for column in columns_to_drop:
                batch_op.drop_column(column)
