"""add admin user management status and audit records

Revision ID: a4c1d9e7b62f
Revises: 6d91a4c73e2b
Create Date: 2026-11-30 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a4c1d9e7b62f"
down_revision: Union[str, Sequence[str], None] = "6d91a4c73e2b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.create_table(
        "admin_user_actions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("admin_user_id", sa.Integer(), nullable=False),
        sa.Column("target_user_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("changed_fields", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["admin_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["target_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_admin_user_actions_admin_user_id",
        "admin_user_actions",
        ["admin_user_id"],
    )
    op.create_index(
        "ix_admin_user_actions_target_user_id",
        "admin_user_actions",
        ["target_user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_admin_user_actions_target_user_id",
        table_name="admin_user_actions",
    )
    op.drop_index(
        "ix_admin_user_actions_admin_user_id",
        table_name="admin_user_actions",
    )
    op.drop_table("admin_user_actions")
    op.drop_column("users", "is_active")
