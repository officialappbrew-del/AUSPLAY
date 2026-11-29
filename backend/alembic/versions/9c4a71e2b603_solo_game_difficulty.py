"""persist computer difficulty for solo games

Revision ID: 9c4a71e2b603
Revises: 2a9c5e1f4b73
Create Date: 2026-11-29 16:21:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9c4a71e2b603"
down_revision: Union[str, Sequence[str], None] = "2a9c5e1f4b73"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "solo_game_sessions",
        sa.Column(
            "difficulty",
            sa.String(length=16),
            server_default="medium",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("solo_game_sessions", "difficulty")
