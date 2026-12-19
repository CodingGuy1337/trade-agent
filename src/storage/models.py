
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class MarketObservation(Base):
    __tablename__ = "market_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[str] = mapped_column(Text, nullable=False)
    collected_at: Mapped[str] = mapped_column(Text, nullable=False)
    bid: Mapped[float] = mapped_column(Float, nullable=False)
    ask: Mapped[float] = mapped_column(Float, nullable=False)
    midpoint: Mapped[float] = mapped_column(Float, nullable=False)
    spread: Mapped[float] = mapped_column(Float, nullable=False)

    __table_args__ = (
        Index("idx_market_symbol_time", "symbol", "observed_at"),
    )


class AgentCycle(Base):
    __tablename__ = "agent_cycles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[str] = mapped_column(Text, nullable=False)
    completed_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'running'"),
    )


class AgentEvent(Base):
    __tablename__ = "agent_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cycle_id: Mapped[int] = mapped_column(
        ForeignKey("agent_cycles.id"),
        nullable=False,
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    timestamp: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint("cycle_id", "sequence"),
    )


class MarketBar(Base):
    __tablename__ = "market_bars"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(Text, nullable=False)
    timeframe: Mapped[str] = mapped_column(Text, nullable=False)
    timestamp: Mapped[str] = mapped_column(Text, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)
    trade_count: Mapped[int | None] = mapped_column(Integer)
    vwap: Mapped[float | None] = mapped_column(Float)

    __table_args__ = (
        UniqueConstraint("symbol", "timeframe", "timestamp"),
        Index(
            "idx_market_bars_lookup",
            "symbol",
            "timeframe",
            "timestamp",
        ),
    )


class MarketHypothesis(Base):
    __tablename__ = "market_hypotheses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(Text, nullable=False)
    timeframe: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    hypothesis: Mapped[str] = mapped_column(Text, nullable=False)
    predicted_direction: Mapped[str] = mapped_column(Text, nullable=False)
    predicted_return: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    horizon_periods: Mapped[int] = mapped_column(Integer, nullable=False)
    reference_price: Mapped[float] = mapped_column(Float, nullable=False)
    reference_timestamp: Mapped[str] = mapped_column(Text, nullable=False)
    supporting_state: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        nullable=False,
    )
    invalidation_conditions: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'pending'"),
    )
    evaluated_at: Mapped[str | None] = mapped_column(Text)
    actual_price: Mapped[float | None] = mapped_column(Float)
    actual_return: Mapped[float | None] = mapped_column(Float)
    prediction_error: Mapped[float | None] = mapped_column(Float)
    evaluation_notes: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(
            "predicted_direction IN ('bullish', 'bearish', 'neutral')",
            name="ck_market_hypotheses_direction",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_market_hypotheses_confidence",
        ),
        CheckConstraint(
            "horizon_periods > 0",
            name="ck_market_hypotheses_horizon",
        ),
        CheckConstraint(
            "reference_price > 0",
            name="ck_market_hypotheses_reference_price",
        ),
        CheckConstraint(
            "status IN ('pending', 'evaluated', 'expired', 'invalidated')",
            name="ck_market_hypotheses_status",
        ),
        CheckConstraint(
            "status != 'evaluated' OR "
            "(evaluated_at IS NOT NULL AND actual_price IS NOT NULL "
            "AND actual_return IS NOT NULL AND prediction_error IS NOT NULL)",
            name="ck_market_hypotheses_evaluated_fields",
        ),
        Index(
            "idx_market_hypotheses_status_lookup",
            "status",
            "symbol",
            "timeframe",
            "created_at",
        ),
    )


class Instrument(Base):
    __tablename__ = "instruments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    asset_class: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("1"),
    )
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "asset_class IN ('crypto', 'equity')",
            name="ck_instruments_asset_class",
        ),
    )


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cycle_id: Mapped[int | None] = mapped_column(ForeignKey("agent_cycles.id"))
    captured_at: Mapped[str] = mapped_column(Text, nullable=False)
    capture_phase: Mapped[str] = mapped_column(Text, nullable=False)
    broker_account_id: Mapped[str] = mapped_column(Text, nullable=False)
    equity: Mapped[float] = mapped_column(Float, nullable=False)
    portfolio_value: Mapped[float] = mapped_column(Float, nullable=False)
    cash: Mapped[float] = mapped_column(Float, nullable=False)
    buying_power: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    open_orders: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON,
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "capture_phase IN ('pre_reasoning', 'pre_execution', 'reconciliation')",
            name="ck_portfolio_snapshots_phase",
        ),
        Index(
            "idx_portfolio_snapshots_cycle",
            "cycle_id",
            "captured_at",
        ),
    )


class PositionSnapshot(Base):
    __tablename__ = "position_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    portfolio_snapshot_id: Mapped[int] = mapped_column(
        ForeignKey("portfolio_snapshots.id"),
        nullable=False,
    )
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id"),
        nullable=False,
    )
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    average_entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    current_price: Mapped[float] = mapped_column(Float, nullable=False)
    market_value: Mapped[float] = mapped_column(Float, nullable=False)
    unrealized_pl: Mapped[float] = mapped_column(Float, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "portfolio_snapshot_id",
            "instrument_id",
            name="uq_position_snapshot_instrument",
        ),
    )


class Decision(Base):
    __tablename__ = "decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cycle_id: Mapped[int] = mapped_column(
        ForeignKey("agent_cycles.id"),
        nullable=False,
    )
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id"),
        nullable=False,
    )
    hypothesis_id: Mapped[int | None] = mapped_column(
        ForeignKey("market_hypotheses.id"),
    )
    portfolio_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("portfolio_snapshots.id"),
    )
    risk_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("portfolio_snapshots.id"),
    )
    decision_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'proposed'"),
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    intended_position_size: Mapped[float | None] = mapped_column(Float)
    intended_order_type: Mapped[str | None] = mapped_column(Text)
    reference_price: Mapped[float | None] = mapped_column(Float)
    reference_timestamp: Mapped[str | None] = mapped_column(Text)
    expected_return: Mapped[float | None] = mapped_column(Float)
    expected_horizon_periods: Mapped[int | None] = mapped_column(Integer)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    supporting_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    risk_validation: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    risk_rejection_reason: Mapped[str | None] = mapped_column(Text)
    execution_status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'not_started'"),
    )
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "decision_type IN ('BUY', 'SELL', 'HOLD', 'REJECT')",
            name="ck_decisions_type",
        ),
        CheckConstraint(
            "status IN ('proposed', 'approved', 'rejected', 'submitted', "
            "'partially_filled', 'filled', 'cancelled', 'failed', 'expired')",
            name="ck_decisions_status",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_decisions_confidence",
        ),
        CheckConstraint(
            "intended_position_size IS NULL OR intended_position_size > 0",
            name="ck_decisions_position_size",
        ),
        CheckConstraint(
            "intended_order_type IS NULL OR intended_order_type = 'market'",
            name="ck_decisions_order_type",
        ),
        CheckConstraint(
            "reference_price IS NULL OR reference_price > 0",
            name="ck_decisions_reference_price",
        ),
        CheckConstraint(
            "expected_horizon_periods IS NULL OR expected_horizon_periods > 0",
            name="ck_decisions_horizon",
        ),
        UniqueConstraint(
            "cycle_id",
            "instrument_id",
            name="uq_decisions_cycle_instrument",
        ),
        Index("idx_decisions_status_created", "status", "created_at"),
        Index("idx_decisions_hypothesis", "hypothesis_id"),
    )


class PaperOrder(Base):
    __tablename__ = "paper_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    decision_id: Mapped[int] = mapped_column(
        ForeignKey("decisions.id"),
        nullable=False,
        unique=True,
    )
    client_order_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    broker_order_id: Mapped[str | None] = mapped_column(Text, unique=True)
    symbol: Mapped[str] = mapped_column(Text, nullable=False)
    side: Mapped[str] = mapped_column(Text, nullable=False)
    order_type: Mapped[str] = mapped_column(Text, nullable=False)
    requested_quantity: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    filled_quantity: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        server_default=text("0"),
    )
    filled_average_price: Mapped[float | None] = mapped_column(Float)
    submission_attempted_at: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
    broker_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error_message: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(
            "side IN ('buy', 'sell')",
            name="ck_paper_orders_side",
        ),
        CheckConstraint(
            "order_type = 'market'",
            name="ck_paper_orders_order_type",
        ),
        CheckConstraint(
            "requested_quantity > 0 AND filled_quantity >= 0",
            name="ck_paper_orders_quantities",
        ),
        CheckConstraint(
            "status IN ('pending_submission', 'submission_unknown', 'submitted', "
            "'partially_filled', 'filled', 'cancelled', 'rejected', 'failed')",
            name="ck_paper_orders_status",
        ),
        Index("idx_paper_orders_status", "status"),
    )


class PaperFill(Base):
    __tablename__ = "paper_fills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("paper_orders.id"),
        nullable=False,
    )
    fill_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    broker_fill_id: Mapped[str | None] = mapped_column(Text)
    filled_at: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    fee: Mapped[float | None] = mapped_column(Float)

    __table_args__ = (
        UniqueConstraint(
            "order_id",
            "fill_sequence",
            name="uq_paper_fills_sequence",
        ),
        CheckConstraint(
            "quantity > 0 AND price > 0",
            name="ck_paper_fills_values",
        ),
    )


class QuoteCandle(Base):
    __tablename__ = "quote_candles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(Text, nullable=False)
    timeframe: Mapped[int] = mapped_column(Integer, nullable=False)
    timestamp: Mapped[str] = mapped_column(Text, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    observation_count: Mapped[int] = mapped_column(Integer, nullable=False)
    is_closed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("1"),
    )

    __table_args__ = (
        UniqueConstraint("symbol", "timeframe", "timestamp"),
    )
