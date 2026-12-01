"""support practice room departures and game changes

Revision ID: 8b7fd930c0a1
Revises: 41d8e6a90c2b
Create Date: 2026-12-01 20:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "8b7fd930c0a1"
down_revision: Union[str, Sequence[str], None] = "41d8e6a90c2b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    room_columns = {column["name"] for column in inspector.get_columns("practice_rooms")}
    if "closed_at" not in room_columns:
        op.add_column(
            "practice_rooms",
            sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        )

    seat_columns = {column["name"] for column in inspector.get_columns("practice_room_seats")}
    indexes = {index["name"] for index in inspector.get_indexes("practice_room_seats")}
    if (
        "left_at" not in seat_columns
        or "left_round" not in seat_columns
        or "uq_practice_room_active_seat_number" not in indexes
        or "uq_practice_room_active_user" not in indexes
    ):
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table(
                "practice_room_seats",
                naming_convention={
                    "uq": "uq_%(table_name)s_%(column_0_name)s_%(column_1_name)s",
                },
            ) as batch_op:
                if "left_at" not in seat_columns:
                    batch_op.add_column(
                        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True)
                    )
                if "left_round" not in seat_columns:
                    batch_op.add_column(
                        sa.Column("left_round", sa.Integer(), nullable=True)
                    )
                if "uq_practice_room_active_seat_number" not in indexes:
                    batch_op.drop_constraint(
                        "uq_practice_room_seats_room_id_seat_number",
                        type_="unique",
                    )
                if "uq_practice_room_active_user" not in indexes:
                    batch_op.drop_constraint(
                        "uq_practice_room_seats_room_id_user_id",
                        type_="unique",
                    )
        else:
            if "left_at" not in seat_columns:
                op.add_column(
                    "practice_room_seats",
                    sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
                )
            if "left_round" not in seat_columns:
                op.add_column(
                    "practice_room_seats",
                    sa.Column("left_round", sa.Integer(), nullable=True),
                )
            unique_constraints = inspector.get_unique_constraints("practice_room_seats")
            for columns in (["room_id", "seat_number"], ["room_id", "user_id"]):
                index_name = (
                    "uq_practice_room_active_seat_number"
                    if columns == ["room_id", "seat_number"]
                    else "uq_practice_room_active_user"
                )
                if index_name not in indexes:
                    constraint = next(
                        (item for item in unique_constraints if item["column_names"] == columns),
                        None,
                    )
                    if constraint is not None:
                        op.drop_constraint(
                            constraint["name"],
                            "practice_room_seats",
                            type_="unique",
                        )

        if "uq_practice_room_active_seat_number" not in indexes:
            op.create_index(
                "uq_practice_room_active_seat_number",
                "practice_room_seats",
                ["room_id", "seat_number"],
                unique=True,
                postgresql_where=sa.text("left_at IS NULL"),
                sqlite_where=sa.text("left_at IS NULL"),
            )
        if "uq_practice_room_active_user" not in indexes:
            op.create_index(
                "uq_practice_room_active_user",
                "practice_room_seats",
                ["room_id", "user_id"],
                unique=True,
                postgresql_where=sa.text("left_at IS NULL"),
                sqlite_where=sa.text("left_at IS NULL"),
            )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    indexes = {index["name"] for index in inspector.get_indexes("practice_room_seats")}
    for index_name in (
        "uq_practice_room_active_seat_number",
        "uq_practice_room_active_user",
    ):
        if index_name in indexes:
            op.drop_index(index_name, table_name="practice_room_seats")
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table(
            "practice_room_seats",
            naming_convention={
                "uq": "uq_%(table_name)s_%(column_0_name)s_%(column_1_name)s",
            },
        ) as batch_op:
            batch_op.create_unique_constraint(
                "uq_practice_room_seats_room_id_seat_number",
                ["room_id", "seat_number"],
            )
            batch_op.create_unique_constraint(
                "uq_practice_room_seats_room_id_user_id",
                ["room_id", "user_id"],
            )
            batch_op.drop_column("left_round")
            batch_op.drop_column("left_at")
    else:
        op.create_unique_constraint(
            "practice_room_seats_room_id_seat_number",
            "practice_room_seats",
            ["room_id", "seat_number"],
        )
        op.drop_column("practice_room_seats", "left_round")
        op.drop_column("practice_room_seats", "left_at")

    room_columns = {column["name"] for column in inspector.get_columns("practice_rooms")}
    if "closed_at" in room_columns:
        op.drop_column("practice_rooms", "closed_at")
