"""index the finished-game history query

Revision ID: 2a9c5e1f4b73
Revises: b7e26f93a410
Create Date: 2026-11-29 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "2a9c5e1f4b73"
down_revision: Union[str, Sequence[str], None] = "b7e26f93a410"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


GAME_TABLES = (
    "draughts_games",
    "ludo_games",
    "whot_games",
    "chess_games",
    "golf_games",
    "polo_games",
    "snooker_games",
)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table_name in GAME_TABLES:
        if not inspector.has_table(table_name):
            continue
        index_name = f"ix_{table_name}_finished_updated_at"
        indexes = {index["name"] for index in inspector.get_indexes(table_name)}
        if index_name in indexes:
            continue
        op.create_index(
            index_name,
            table_name,
            ["updated_at"],
            unique=False,
            postgresql_where=sa.text("status = 'finished'"),
            sqlite_where=sa.text("status = 'finished'"),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table_name in GAME_TABLES:
        if not inspector.has_table(table_name):
            continue
        index_name = f"ix_{table_name}_finished_updated_at"
        indexes = {index["name"] for index in inspector.get_indexes(table_name)}
        if index_name in indexes:
            op.drop_index(index_name, table_name=table_name)
