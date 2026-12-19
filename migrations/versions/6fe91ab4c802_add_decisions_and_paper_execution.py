"""add persistent decisions and paper execution records

Revision ID: 6fe91ab4c802
Revises: 3c4b8f91a2d7
Create Date: 2026-12-19

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "6fe91ab4c802"
down_revision: Union[str, Sequence[str], None] = "3c4b8f91a2d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "instruments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.Text(), nullable=False),
        sa.Column("asset_class", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "asset_class IN ('crypto', 'equity')",
            name="ck_instruments_asset_class",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("symbol"),
    )
    op.create_table(
        "portfolio_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("cycle_id", sa.Integer(), nullable=True),
        sa.Column("captured_at", sa.Text(), nullable=False),
        sa.Column("capture_phase", sa.Text(), nullable=False),
        sa.Column("broker_account_id", sa.Text(), nullable=False),
        sa.Column("equity", sa.Float(), nullable=False),
        sa.Column("portfolio_value", sa.Float(), nullable=False),
        sa.Column("cash", sa.Float(), nullable=False),
        sa.Column("buying_power", sa.Float(), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("open_orders", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "capture_phase IN ('pre_reasoning', 'pre_execution', 'reconciliation')",
            name="ck_portfolio_snapshots_phase",
        ),
        sa.ForeignKeyConstraint(["cycle_id"], ["agent_cycles.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_portfolio_snapshots_cycle",
        "portfolio_snapshots",
        ["cycle_id", "captured_at"],
    )
    op.create_table(
        "position_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("portfolio_snapshot_id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("average_entry_price", sa.Float(), nullable=False),
        sa.Column("current_price", sa.Float(), nullable=False),
        sa.Column("market_value", sa.Float(), nullable=False),
        sa.Column("unrealized_pl", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
        ),
        sa.ForeignKeyConstraint(
            ["portfolio_snapshot_id"],
            ["portfolio_snapshots.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "portfolio_snapshot_id",
            "instrument_id",
            name="uq_position_snapshot_instrument",
        ),
    )
    op.create_table(
        "decisions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("cycle_id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("hypothesis_id", sa.Integer(), nullable=True),
        sa.Column("portfolio_snapshot_id", sa.Integer(), nullable=True),
        sa.Column("risk_snapshot_id", sa.Integer(), nullable=True),
        sa.Column("decision_type", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            server_default=sa.text("'proposed'"),
            nullable=False,
        ),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("intended_position_size", sa.Float(), nullable=True),
        sa.Column("intended_order_type", sa.Text(), nullable=True),
        sa.Column("reference_price", sa.Float(), nullable=True),
        sa.Column("reference_timestamp", sa.Text(), nullable=True),
        sa.Column("expected_return", sa.Float(), nullable=True),
        sa.Column("expected_horizon_periods", sa.Integer(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("supporting_state", sa.JSON(), nullable=False),
        sa.Column("risk_validation", sa.JSON(), nullable=True),
        sa.Column("risk_rejection_reason", sa.Text(), nullable=True),
        sa.Column(
            "execution_status",
            sa.Text(),
            server_default=sa.text("'not_started'"),
            nullable=False,
        ),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "decision_type IN ('BUY', 'SELL', 'HOLD', 'REJECT')",
            name="ck_decisions_type",
        ),
        sa.CheckConstraint(
            "status IN ('proposed', 'approved', 'rejected', 'submitted', "
            "'partially_filled', 'filled', 'cancelled', 'failed', 'expired')",
            name="ck_decisions_status",
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_decisions_confidence",
        ),
        sa.CheckConstraint(
            "intended_position_size IS NULL OR intended_position_size > 0",
            name="ck_decisions_position_size",
        ),
        sa.CheckConstraint(
            "intended_order_type IS NULL OR intended_order_type = 'market'",
            name="ck_decisions_order_type",
        ),
        sa.CheckConstraint(
            "reference_price IS NULL OR reference_price > 0",
            name="ck_decisions_reference_price",
        ),
        sa.CheckConstraint(
            "expected_horizon_periods IS NULL OR expected_horizon_periods > 0",
            name="ck_decisions_horizon",
        ),
        sa.ForeignKeyConstraint(["cycle_id"], ["agent_cycles.id"]),
        sa.ForeignKeyConstraint(["hypothesis_id"], ["market_hypotheses.id"]),
        sa.ForeignKeyConstraint(["instrument_id"], ["instruments.id"]),
        sa.ForeignKeyConstraint(
            ["portfolio_snapshot_id"],
            ["portfolio_snapshots.id"],
        ),
        sa.ForeignKeyConstraint(
            ["risk_snapshot_id"],
            ["portfolio_snapshots.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "cycle_id",
            "instrument_id",
            name="uq_decisions_cycle_instrument",
        ),
    )
    op.create_index(
        "idx_decisions_status_created",
        "decisions",
        ["status", "created_at"],
    )
    op.create_index(
        "idx_decisions_hypothesis",
        "decisions",
        ["hypothesis_id"],
    )
    op.create_table(
        "paper_orders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("decision_id", sa.Integer(), nullable=False),
        sa.Column("client_order_id", sa.Text(), nullable=False),
        sa.Column("broker_order_id", sa.Text(), nullable=True),
        sa.Column("symbol", sa.Text(), nullable=False),
        sa.Column("side", sa.Text(), nullable=False),
        sa.Column("order_type", sa.Text(), nullable=False),
        sa.Column("requested_quantity", sa.Float(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "filled_quantity",
            sa.Float(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("filled_average_price", sa.Float(), nullable=True),
        sa.Column("submission_attempted_at", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.Column("broker_payload", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "side IN ('buy', 'sell')",
            name="ck_paper_orders_side",
        ),
        sa.CheckConstraint(
            "order_type = 'market'",
            name="ck_paper_orders_order_type",
        ),
        sa.CheckConstraint(
            "requested_quantity > 0 AND filled_quantity >= 0",
            name="ck_paper_orders_quantities",
        ),
        sa.CheckConstraint(
            "status IN ('pending_submission', 'submission_unknown', 'submitted', "
            "'partially_filled', 'filled', 'cancelled', 'rejected', 'failed')",
            name="ck_paper_orders_status",
        ),
        sa.ForeignKeyConstraint(["decision_id"], ["decisions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("broker_order_id"),
        sa.UniqueConstraint("client_order_id"),
        sa.UniqueConstraint("decision_id"),
    )
    op.create_index("idx_paper_orders_status", "paper_orders", ["status"])
    op.create_table(
        "paper_fills",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("fill_sequence", sa.Integer(), nullable=False),
        sa.Column("broker_fill_id", sa.Text(), nullable=True),
        sa.Column("filled_at", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("fee", sa.Float(), nullable=True),
        sa.CheckConstraint(
            "quantity > 0 AND price > 0",
            name="ck_paper_fills_values",
        ),
        sa.ForeignKeyConstraint(["order_id"], ["paper_orders.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "order_id",
            "fill_sequence",
            name="uq_paper_fills_sequence",
        ),
    )


def downgrade() -> None:
    op.drop_table("paper_fills")
    op.drop_index("idx_paper_orders_status", table_name="paper_orders")
    op.drop_table("paper_orders")
    op.drop_index("idx_decisions_hypothesis", table_name="decisions")
    op.drop_index("idx_decisions_status_created", table_name="decisions")
    op.drop_table("decisions")
    op.drop_table("position_snapshots")
    op.drop_index(
        "idx_portfolio_snapshots_cycle",
        table_name="portfolio_snapshots",
    )
    op.drop_table("portfolio_snapshots")
    op.drop_table("instruments")
