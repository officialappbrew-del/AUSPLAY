"""add atomic virtual accumulator wagers

Revision ID: ee71b40a6293
Revises: a4c1d9e7b62f
Create Date: 2026-11-30 09:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "ee71b40a6293"
down_revision: Union[str, Sequence[str], None] = "a4c1d9e7b62f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "virtual_accumulators",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("request_key", sa.String(length=48), nullable=False),
        sa.Column("stake_kobo", sa.Integer(), nullable=False),
        sa.Column("combined_odds_milli", sa.BigInteger(), nullable=False),
        sa.Column("potential_payout_kobo", sa.Integer(), nullable=False),
        sa.Column("payout_kobo", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "stake_kobo >= 100",
            name="ck_virtual_accumulator_stake",
        ),
        sa.CheckConstraint(
            "combined_odds_milli > 0",
            name="ck_virtual_accumulator_odds",
        ),
        sa.CheckConstraint(
            "potential_payout_kobo >= 0",
            name="ck_virtual_accumulator_potential_payout",
        ),
        sa.CheckConstraint(
            "payout_kobo IS NULL OR payout_kobo >= 0",
            name="ck_virtual_accumulator_payout",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "request_key"),
    )
    op.create_index(
        "ix_virtual_accumulators_user_id",
        "virtual_accumulators",
        ["user_id"],
    )
    op.create_index(
        "ix_virtual_accumulators_status",
        "virtual_accumulators",
        ["status"],
    )
    op.create_index(
        "ix_virtual_accumulators_user_created",
        "virtual_accumulators",
        ["user_id", "created_at"],
    )
    op.create_table(
        "virtual_accumulator_selections",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("accumulator_id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("outcome_key", sa.String(length=16), nullable=False),
        sa.Column("odds_milli", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "odds_milli > 0",
            name="ck_virtual_accumulator_selection_odds",
        ),
        sa.ForeignKeyConstraint(
            ["accumulator_id"],
            ["virtual_accumulators.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["round_id"], ["virtual_rounds.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "accumulator_id",
            "round_id",
            name="uq_virtual_accumulator_selection_round",
        ),
    )
    op.create_index(
        "ix_virtual_accumulator_selections_accumulator_id",
        "virtual_accumulator_selections",
        ["accumulator_id"],
    )
    op.create_index(
        "ix_virtual_accumulator_selections_round_id",
        "virtual_accumulator_selections",
        ["round_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_virtual_accumulator_selections_round_id",
        table_name="virtual_accumulator_selections",
    )
    op.drop_index(
        "ix_virtual_accumulator_selections_accumulator_id",
        table_name="virtual_accumulator_selections",
    )
    op.drop_table("virtual_accumulator_selections")
    op.drop_index(
        "ix_virtual_accumulators_user_created",
        table_name="virtual_accumulators",
    )
    op.drop_index(
        "ix_virtual_accumulators_status",
        table_name="virtual_accumulators",
    )
    op.drop_index(
        "ix_virtual_accumulators_user_id",
        table_name="virtual_accumulators",
    )
    op.drop_table("virtual_accumulators")
