"""add agreed house rules to Whot practice rooms

Revision ID: c8a9d12f34e5
Revises: 8b7fd930c0a1
Create Date: 2026-12-02 06:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c8a9d12f34e5"
down_revision: Union[str, Sequence[str], None] = "8b7fd930c0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    columns = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("practice_rooms")
    }
    if "whot_rules" not in columns:
        op.add_column(
            "practice_rooms",
            sa.Column("whot_rules", sa.JSON(), nullable=True),
        )


def downgrade() -> None:
    columns = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("practice_rooms")
    }
    if "whot_rules" in columns:
        op.drop_column("practice_rooms", "whot_rules")
