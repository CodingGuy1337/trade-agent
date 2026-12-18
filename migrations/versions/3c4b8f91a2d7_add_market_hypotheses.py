"""add persistent market hypotheses

Revision ID: 3c4b8f91a2d7
Revises: 0da5a932bbbb
Create Date: 2026-12-18

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "3c4b8f91a2d7"
down_revision: Union[str, Sequence[str], None] = "0da5a932bbbb"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_IMMUTABLE_COLUMNS = (
    "symbol",
    "timeframe",
    "created_at",
    "hypothesis",
    "predicted_direction",
    "predicted_return",
    "confidence",
    "horizon_periods",
    "reference_price",
    "reference_timestamp",
    "supporting_state",
    "invalidation_conditions",
)


def upgrade() -> None:
    op.create_table(
        "market_hypotheses",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.Text(), nullable=False),
        sa.Column("timeframe", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("hypothesis", sa.Text(), nullable=False),
        sa.Column("predicted_direction", sa.Text(), nullable=False),
        sa.Column("predicted_return", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("horizon_periods", sa.Integer(), nullable=False),
        sa.Column("reference_price", sa.Float(), nullable=False),
        sa.Column("reference_timestamp", sa.Text(), nullable=False),
        sa.Column("supporting_state", sa.JSON(), nullable=False),
        sa.Column("invalidation_conditions", sa.JSON(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column("evaluated_at", sa.Text(), nullable=True),
        sa.Column("actual_price", sa.Float(), nullable=True),
        sa.Column("actual_return", sa.Float(), nullable=True),
        sa.Column("prediction_error", sa.Float(), nullable=True),
        sa.Column("evaluation_notes", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "predicted_direction IN ('bullish', 'bearish', 'neutral')",
            name="ck_market_hypotheses_direction",
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_market_hypotheses_confidence",
        ),
        sa.CheckConstraint(
            "horizon_periods > 0",
            name="ck_market_hypotheses_horizon",
        ),
        sa.CheckConstraint(
            "reference_price > 0",
            name="ck_market_hypotheses_reference_price",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'evaluated', 'expired', 'invalidated')",
            name="ck_market_hypotheses_status",
        ),
        sa.CheckConstraint(
            "status != 'evaluated' OR "
            "(evaluated_at IS NOT NULL AND actual_price IS NOT NULL "
            "AND actual_return IS NOT NULL AND prediction_error IS NOT NULL)",
            name="ck_market_hypotheses_evaluated_fields",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_market_hypotheses_status_lookup",
        "market_hypotheses",
        ["status", "symbol", "timeframe", "created_at"],
        unique=False,
    )

    immutable_columns = ", ".join(f'"{column}"' for column in _IMMUTABLE_COLUMNS)
    op.execute(
        "CREATE TRIGGER trg_market_hypotheses_immutable "
        "BEFORE UPDATE OF "
        f"{immutable_columns} ON market_hypotheses "
        "BEGIN "
        "SELECT RAISE(ABORT, 'market hypothesis predictions are immutable'); "
        "END"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_market_hypotheses_immutable")
    op.drop_index(
        "idx_market_hypotheses_status_lookup",
        table_name="market_hypotheses",
    )
    op.drop_table("market_hypotheses")
