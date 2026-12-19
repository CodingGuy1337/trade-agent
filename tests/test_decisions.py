from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from alpaca.common.enums import BaseURL
from alpaca.common.exceptions import APIError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.decision import paper_execution, risk, tools
from src.agent import main as agent_main
from src.storage import database, decisions, instruments
from src.storage.models import AgentCycle, Base, MarketHypothesis, PaperFill


@pytest.fixture
def isolated_database(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_sessions = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(database, "SessionLocal", test_sessions)
    monkeypatch.setattr(decisions, "SessionLocal", test_sessions)
    monkeypatch.setattr(instruments, "SessionLocal", test_sessions)
    monkeypatch.setattr(
        risk,
        "get_latest_observation",
        lambda _symbol: {
            "symbol": "BTC/USD",
            "midpoint": 10_000.0,
            "observed_at": (
                datetime.now(timezone.utc) - timedelta(seconds=1)
            ).isoformat(),
        },
    )
    monkeypatch.setattr(risk, "get_orders_for_reconciliation", lambda: [])
    with test_sessions.begin() as session:
        cycle = AgentCycle(
            started_at=datetime.now(timezone.utc).isoformat(),
            status="running",
        )
        session.add(cycle)
        session.flush()
        cycle_id = cycle.id
        hypothesis = MarketHypothesis(
            symbol="BTC/USD",
            timeframe="1Hour",
            created_at=datetime.now(timezone.utc).isoformat(),
            hypothesis="BTC may rise over the next hour.",
            predicted_direction="bullish",
            predicted_return=0.01,
            confidence=0.55,
            horizon_periods=1,
            reference_price=10_000.0,
            reference_timestamp=datetime.now(timezone.utc).isoformat(),
            supporting_state={"trend": "mixed"},
            invalidation_conditions=["Price closes below 9,800."],
            status="pending",
        )
        session.add(hypothesis)
        session.flush()
        hypothesis_id = hypothesis.id
    yield {
        "sessions": test_sessions,
        "cycle_id": cycle_id,
        "hypothesis_id": hypothesis_id,
    }
    engine.dispose()


def create_order_decision(isolated_database):
    instruments.ensure_instrument("BTC/USD")
    saved = decisions.create_decision(
        cycle_id=isolated_database["cycle_id"],
        proposal={
            "symbol": "BTC/USD",
            "decision_type": "BUY",
            "hypothesis_id": isolated_database["hypothesis_id"],
            "confidence": 0.6,
            "intended_position_size": 0.001,
            "intended_order_type": "market",
            "expected_return": 0.01,
            "expected_horizon_periods": 1,
            "rationale": "A test proposal based on the saved hypothesis.",
        },
        reference_price=10_000,
        reference_timestamp=datetime.now(timezone.utc).isoformat(),
        supporting_state={"price": {"latest": 10_000}},
        portfolio_snapshot_id=None,
    )
    decisions.transition_decision(
        saved["id"],
        "approved",
        risk_validation={"approved": True},
    )
    return decisions.get_decision(saved["id"])


class FakePaperClient:
    _base_url = BaseURL.TRADING_PAPER

    def __init__(self):
        self.orders = {}
        self.submissions = 0

    def get_account(self):
        return SimpleNamespace(
            id="paper-account",
            status="ACTIVE",
            equity="1000",
            portfolio_value="1000",
            cash="1000",
            buying_power="1000",
            currency="USD",
            trading_blocked=False,
            account_blocked=False,
        )

    def get_all_positions(self):
        return []

    def get_orders(self, _request):
        return list(self.orders.values())

    def get_order_by_client_id(self, client_order_id):
        return self.orders.get(client_order_id)

    def get_order_by_id(self, broker_order_id):
        return next(
            order
            for order in self.orders.values()
            if order["id"] == broker_order_id
        )

    def submit_order(self, request):
        self.submissions += 1
        order = {
            "id": "broker-order-1",
            "client_order_id": request.client_order_id,
            "symbol": request.symbol,
            "side": request.side.value,
            "status": "new",
            "qty": str(request.qty),
            "filled_qty": "0",
            "filled_avg_price": None,
            "submitted_at": datetime.now(timezone.utc).isoformat(),
        }
        self.orders[request.client_order_id] = order
        return order


def test_paper_execution_is_off_by_default_and_validates_toggle(monkeypatch):
    monkeypatch.delenv("TRADE_AGENT_PAPER_EXECUTION_ENABLED", raising=False)
    assert paper_execution.execution_enabled() is False
    monkeypatch.setenv("TRADE_AGENT_PAPER_EXECUTION_ENABLED", "true")
    assert paper_execution.execution_enabled() is True
    monkeypatch.setenv("TRADE_AGENT_PAPER_EXECUTION_ENABLED", "sometimes")
    with pytest.raises(ValueError, match="must be 'true' or 'false'"):
        paper_execution.execution_enabled()


def test_service_rejects_non_paper_endpoint():
    client = FakePaperClient()
    client._base_url = BaseURL.TRADING_LIVE
    with pytest.raises(RuntimeError, match="not configured for Alpaca paper"):
        paper_execution.PaperExecutionService(client)


def test_persists_paper_snapshot_and_position_data(isolated_database):
    client = FakePaperClient()
    client.get_all_positions = lambda: [
        SimpleNamespace(
            symbol="BTC/USD",
            qty="0.002",
            side="long",
            asset_class="crypto",
            avg_entry_price="9800",
            current_price="10000",
            market_value="20",
            unrealized_pl="0.4",
        )
    ]
    service = paper_execution.PaperExecutionService(client)

    snapshot = service.capture_portfolio(
        isolated_database["cycle_id"],
        capture_phase="pre_reasoning",
    )

    assert snapshot["account_id"] == "paper-account"
    assert snapshot["positions"][0]["symbol"] == "BTC/USD"
    assert snapshot["positions"][0]["quantity"] == 0.002
    assert snapshot["open_orders"] == []


def test_submission_is_persisted_first_and_idempotent(
    isolated_database,
    monkeypatch,
):
    monkeypatch.setenv("TRADE_AGENT_PAPER_EXECUTION_ENABLED", "true")
    decision = create_order_decision(isolated_database)
    client = FakePaperClient()
    service = paper_execution.PaperExecutionService(client)

    first = service.submit_approved_decision(decision)
    second = service.submit_approved_decision(
        decisions.get_decision(decision["id"])
    )

    assert first["status"] == "submitted"
    assert second["status"] == "submitted"
    assert client.submissions == 1
    saved = decisions.get_decision(decision["id"])
    assert saved["order"]["client_order_id"] == f"tradeagent-d{decision['id']}"
    assert saved["execution_status"] == "submitted"


def test_submission_timeout_is_marked_unknown_and_never_retried(
    isolated_database,
    monkeypatch,
):
    monkeypatch.setenv("TRADE_AGENT_PAPER_EXECUTION_ENABLED", "true")
    decision = create_order_decision(isolated_database)
    client = FakePaperClient()

    def fail_submission(_request):
        client.submissions += 1
        raise TimeoutError("network timeout")

    client.submit_order = fail_submission
    service = paper_execution.PaperExecutionService(client)

    with pytest.raises(RuntimeError, match="outcome is unknown"):
        service.submit_approved_decision(decision)
    assert decisions.get_decision(decision["id"])["order"]["status"] == (
        "submission_unknown"
    )
    with pytest.raises(RuntimeError, match="not resubmitted"):
        service.submit_approved_decision(decision)
    assert client.submissions == 1


def test_definitive_broker_rejection_is_persisted(isolated_database, monkeypatch):
    monkeypatch.setenv("TRADE_AGENT_PAPER_EXECUTION_ENABLED", "true")
    decision = create_order_decision(isolated_database)
    client = FakePaperClient()

    def reject_order(_request):
        client.submissions += 1
        response = SimpleNamespace(status_code=422)
        http_error = SimpleNamespace(response=response)
        raise APIError(
            '{"code": 42210000, "message": "invalid order"}',
            http_error=http_error,
        )

    client.submit_order = reject_order
    service = paper_execution.PaperExecutionService(client)

    with pytest.raises(RuntimeError, match="Alpaca rejected the paper order"):
        service.submit_approved_decision(decision)

    saved = decisions.get_decision(decision["id"])
    assert saved["status"] == "failed"
    assert saved["execution_status"] == "rejected"
    assert saved["order"]["status"] == "rejected"


def test_risk_rejects_stale_quotes_and_unvalued_open_orders(
    isolated_database,
    monkeypatch,
):
    now = datetime.now(timezone.utc)
    decision = {
        "symbol": "BTC/USD",
        "decision_type": "BUY",
        "intended_position_size": 0.001,
    }
    portfolio = {
        "id": 1,
        "equity": 1000.0,
        "buying_power": 1000.0,
        "positions": [],
        "open_orders": [
            {
                "symbol": "ETH/USD",
                "side": "buy",
                "quantity": 0.1,
                "notional": None,
                "limit_price": None,
                "client_order_id": "untracked",
            }
        ],
    }
    monkeypatch.setattr(
        risk,
        "get_latest_observation",
        lambda _symbol: {
            "midpoint": 10_000.0,
            "observed_at": "2020-01-01T00:00:00+00:00",
        },
    )

    result = risk.validate_decision_risk(decision, portfolio, now=now)

    assert not result.approved
    assert result.checks["market_data_fresh"] is False
    assert result.checks["open_order_exposure_valued"] is False


def test_risk_approves_a_small_order_with_fresh_complete_state(
    isolated_database,
):
    result = risk.validate_decision_risk(
        {
            "symbol": "BTC/USD",
            "decision_type": "BUY",
            "intended_position_size": 0.001,
        },
        {
            "id": 4,
            "equity": 1000.0,
            "buying_power": 1000.0,
            "positions": [],
            "open_orders": [],
        },
    )

    assert result.approved is True
    assert all(result.checks.values())


def test_partial_and_full_fills_persist_only_incremental_deltas(
    isolated_database,
    monkeypatch,
):
    monkeypatch.setenv("TRADE_AGENT_PAPER_EXECUTION_ENABLED", "true")
    decision = create_order_decision(isolated_database)
    client = FakePaperClient()
    service = paper_execution.PaperExecutionService(client)
    service.submit_approved_decision(decision)

    broker_order = client.orders[f"tradeagent-d{decision['id']}"]
    broker_order.update(
        status="partially_filled",
        filled_qty="0.0004",
        filled_avg_price="10000",
    )
    service.reconcile_open_orders()
    broker_order.update(
        status="filled",
        filled_qty="0.001",
        filled_avg_price="10001",
    )
    service.reconcile_open_orders()

    with isolated_database["sessions"]() as session:
        fills = session.execute(
            select(PaperFill).order_by(PaperFill.fill_sequence)
        ).scalars().all()
    assert [fill.quantity for fill in fills] == pytest.approx([0.0004, 0.0006])
    assert [fill.fill_sequence for fill in fills] == [1, 2]


def test_agent_decision_tool_only_saves_a_proposal(
    isolated_database,
    monkeypatch,
):
    now = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(
        "src.market.state_estimator.get_market_state",
        lambda **_kwargs: {
            "status": "success",
            "symbol": "BTC/USD",
            "timestamp": now,
            "price": {"latest": 10_000.0},
        },
    )
    token = tools.set_decision_cycle_context(
        cycle_id=isolated_database["cycle_id"],
        portfolio_snapshot=None,
    )
    try:
        result = tools.propose_trade_decision(
            symbol="BTC/USD",
            decision_type="BUY",
            confidence=0.6,
            rationale="Grounded in the saved forecast.",
            hypothesis_id=isolated_database["hypothesis_id"],
            intended_position_size=0.001,
            intended_order_type="market",
            expected_return=0.01,
            expected_horizon_periods=1,
        )
    finally:
        tools.reset_decision_cycle_context(token)

    assert result["saved"] is True
    assert result["decision"]["status"] == "proposed"
    assert decisions.get_decision(result["decision"]["id"])["order"] is None


def test_agent_orchestrator_records_approval_without_submitting_when_disabled(
    isolated_database,
    monkeypatch,
):
    now = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(
        "src.market.state_estimator.get_market_state",
        lambda **_kwargs: {
            "status": "success",
            "symbol": "BTC/USD",
            "timestamp": now,
            "price": {"latest": 10_000.0},
        },
    )
    token = tools.set_decision_cycle_context(
        cycle_id=isolated_database["cycle_id"],
        portfolio_snapshot=None,
    )
    try:
        result = tools.propose_trade_decision(
            symbol="BTC/USD",
            decision_type="BUY",
            confidence=0.6,
            rationale="Grounded in the saved forecast.",
            hypothesis_id=isolated_database["hypothesis_id"],
            intended_position_size=0.001,
            intended_order_type="market",
            expected_return=0.01,
            expected_horizon_periods=1,
        )
    finally:
        tools.reset_decision_cycle_context(token)
    monkeypatch.setattr(agent_main, "execution_enabled", lambda: False)
    monkeypatch.setattr(agent_main, "record_event", lambda *_args, **_kwargs: None)

    agent_main._process_decision_proposals(
        isolated_database["cycle_id"],
        paper_service=None,
        pre_reasoning_snapshot={
            "id": 2,
            "equity": 1000.0,
            "buying_power": 1000.0,
            "positions": [],
            "open_orders": [],
        },
    )

    saved = decisions.get_decision(result["decision"]["id"])
    assert saved["status"] == "approved"
    assert saved["execution_status"] == "approved_not_submitted"
    assert saved["order"] is None

