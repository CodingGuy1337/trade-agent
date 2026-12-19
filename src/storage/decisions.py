import json
import math
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select

from src.storage.database import SessionLocal
from src.storage.models import (
    AgentCycle,
    Decision,
    Instrument,
    MarketHypothesis,
    PaperFill,
    PaperOrder,
    PortfolioSnapshot,
    PositionSnapshot,
)


_DECISION_TRANSITIONS = {
    "proposed": {"approved", "rejected", "expired"},
    "approved": {"submitted", "rejected", "failed", "expired"},
    "submitted": {
        "partially_filled",
        "filled",
        "cancelled",
        "failed",
    },
    "partially_filled": {"partially_filled", "filled", "cancelled", "failed"},
    "rejected": set(),
    "filled": set(),
    "cancelled": set(),
    "failed": set(),
    "expired": set(),
}

_ORDER_TRANSITIONS = {
    "pending_submission": {
        "pending_submission",
        "submission_unknown",
        "submitted",
        "partially_filled",
        "filled",
        "cancelled",
        "rejected",
        "failed",
    },
    "submission_unknown": {
        "submission_unknown",
        "submitted",
        "partially_filled",
        "filled",
        "cancelled",
        "rejected",
        "failed",
    },
    "submitted": {"submitted", "partially_filled", "filled", "cancelled", "rejected", "failed"},
    "partially_filled": {
        "partially_filled",
        "filled",
        "cancelled",
        "rejected",
        "failed",
    },
    "filled": set(),
    "cancelled": set(),
    "rejected": set(),
    "failed": set(),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _decision_dict(decision: Decision) -> dict[str, Any]:
    return {
        "id": decision.id,
        "cycle_id": decision.cycle_id,
        "instrument_id": decision.instrument_id,
        "hypothesis_id": decision.hypothesis_id,
        "portfolio_snapshot_id": decision.portfolio_snapshot_id,
        "risk_snapshot_id": decision.risk_snapshot_id,
        "decision_type": decision.decision_type,
        "status": decision.status,
        "confidence": decision.confidence,
        "intended_position_size": decision.intended_position_size,
        "intended_order_type": decision.intended_order_type,
        "reference_price": decision.reference_price,
        "reference_timestamp": decision.reference_timestamp,
        "expected_return": decision.expected_return,
        "expected_horizon_periods": decision.expected_horizon_periods,
        "rationale": decision.rationale,
        "supporting_state": decision.supporting_state,
        "risk_validation": decision.risk_validation,
        "risk_rejection_reason": decision.risk_rejection_reason,
        "execution_status": decision.execution_status,
        "created_at": decision.created_at,
        "updated_at": decision.updated_at,
    }


def save_portfolio_snapshot(
    *,
    cycle_id: int,
    capture_phase: str,
    account: dict[str, Any],
    positions: list[dict[str, Any]],
    open_orders: list[dict[str, Any]],
) -> dict[str, Any]:
    """Persist broker-reported account and position state for auditability."""
    if capture_phase not in {"pre_reasoning", "pre_execution", "reconciliation"}:
        raise ValueError("Unsupported portfolio capture phase")
    if not isinstance(account, dict) or not isinstance(positions, list):
        raise TypeError("account and positions must be dictionaries and lists")
    json.dumps(open_orders, allow_nan=False)

    captured_at = _now()
    with SessionLocal.begin() as session:
        if session.get(AgentCycle, cycle_id) is None:
            raise ValueError(f"Agent cycle {cycle_id} does not exist")
        snapshot = PortfolioSnapshot(
            cycle_id=cycle_id,
            captured_at=captured_at,
            capture_phase=capture_phase,
            broker_account_id=str(account["account_id"]),
            equity=float(account["equity"]),
            portfolio_value=float(account["portfolio_value"]),
            cash=float(account["cash"]),
            buying_power=float(account["buying_power"]),
            currency=str(account.get("currency") or "USD"),
            open_orders=open_orders,
        )
        session.add(snapshot)
        session.flush()

        normalized_positions = []
        for position in positions:
            symbol = str(position["symbol"]).strip().upper()
            instrument = session.execute(
                select(Instrument).where(Instrument.symbol == symbol)
            ).scalar_one_or_none()
            if instrument is None:
                asset_class = str(position.get("asset_class") or "crypto").lower()
                if asset_class not in {"crypto", "equity"}:
                    asset_class = "crypto"
                instrument = Instrument(
                    symbol=symbol,
                    asset_class=asset_class,
                    active=True,
                    created_at=captured_at,
                    updated_at=captured_at,
                )
                session.add(instrument)
                session.flush()
            normalized = {
                "portfolio_snapshot_id": snapshot.id,
                "instrument_id": instrument.id,
                "quantity": float(position["quantity"]),
                "average_entry_price": float(position["average_entry_price"]),
                "current_price": float(position["current_price"]),
                "market_value": float(position["market_value"]),
                "unrealized_pl": float(position["unrealized_pl"]),
            }
            session.add(PositionSnapshot(**normalized))
            normalized_positions.append({
                "symbol": symbol,
                "quantity": normalized["quantity"],
                "average_entry_price": normalized["average_entry_price"],
                "current_price": normalized["current_price"],
                "market_value": normalized["market_value"],
                "unrealized_pl": normalized["unrealized_pl"],
            })

        return {
            "id": snapshot.id,
            "captured_at": snapshot.captured_at,
            "capture_phase": snapshot.capture_phase,
            **account,
            "positions": normalized_positions,
            "open_orders": open_orders,
        }


def get_portfolio_snapshot(snapshot_id: int) -> dict[str, Any] | None:
    with SessionLocal() as session:
        snapshot = session.get(PortfolioSnapshot, snapshot_id)
        if snapshot is None:
            return None
        positions = session.execute(
            select(PositionSnapshot, Instrument)
            .join(Instrument, PositionSnapshot.instrument_id == Instrument.id)
            .where(PositionSnapshot.portfolio_snapshot_id == snapshot_id)
        ).all()
        return {
            "id": snapshot.id,
            "cycle_id": snapshot.cycle_id,
            "captured_at": snapshot.captured_at,
            "capture_phase": snapshot.capture_phase,
            "account_id": snapshot.broker_account_id,
            "equity": snapshot.equity,
            "portfolio_value": snapshot.portfolio_value,
            "cash": snapshot.cash,
            "buying_power": snapshot.buying_power,
            "currency": snapshot.currency,
            "positions": [
                {
                    "symbol": instrument.symbol,
                    "quantity": position.quantity,
                    "average_entry_price": position.average_entry_price,
                    "current_price": position.current_price,
                    "market_value": position.market_value,
                    "unrealized_pl": position.unrealized_pl,
                }
                for position, instrument in positions
            ],
            "open_orders": snapshot.open_orders,
        }


def create_decision(
    *,
    cycle_id: int,
    proposal: dict[str, Any],
    reference_price: float | None,
    reference_timestamp: str | None,
    supporting_state: dict[str, Any],
    portfolio_snapshot_id: int | None,
) -> dict[str, Any]:
    """Persist one validated decision per instrument and agent cycle."""
    with SessionLocal.begin() as session:
        cycle = session.get(AgentCycle, cycle_id)
        if cycle is None:
            raise ValueError(f"Agent cycle {cycle_id} does not exist")
        instrument = session.execute(
            select(Instrument).where(
                Instrument.symbol == proposal["symbol"],
                Instrument.active.is_(True),
            )
        ).scalar_one_or_none()
        if instrument is None:
            raise ValueError(
                f"Instrument {proposal['symbol']} is not registered and active"
            )

        hypothesis_id = proposal.get("hypothesis_id")
        if hypothesis_id is not None:
            hypothesis = session.get(MarketHypothesis, hypothesis_id)
            if (
                hypothesis is None
                or hypothesis.symbol != instrument.symbol
                or hypothesis.status in {"expired", "invalidated"}
            ):
                raise ValueError(
                    "The associated hypothesis is missing, incompatible, or inactive"
                )

        existing = session.execute(
            select(Decision).where(
                Decision.cycle_id == cycle_id,
                Decision.instrument_id == instrument.id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            if (
                existing.decision_type == proposal["decision_type"]
                and existing.hypothesis_id == hypothesis_id
                and existing.intended_position_size
                == proposal.get("intended_position_size")
                and existing.expected_return == proposal.get("expected_return")
            ):
                return _decision_dict(existing)
            raise ValueError(
                "A different decision already exists for this instrument and cycle"
            )

        now = _now()
        record = Decision(
            cycle_id=cycle_id,
            instrument_id=instrument.id,
            hypothesis_id=hypothesis_id,
            portfolio_snapshot_id=portfolio_snapshot_id,
            decision_type=proposal["decision_type"],
            status="proposed",
            confidence=float(proposal["confidence"]),
            intended_position_size=proposal.get("intended_position_size"),
            intended_order_type=proposal.get("intended_order_type"),
            reference_price=reference_price,
            reference_timestamp=reference_timestamp,
            expected_return=proposal.get("expected_return"),
            expected_horizon_periods=proposal.get("expected_horizon_periods"),
            rationale=proposal["rationale"],
            supporting_state=supporting_state,
            created_at=now,
            updated_at=now,
        )
        session.add(record)
        session.flush()
        return _decision_dict(record)


def get_decision(decision_id: int) -> dict[str, Any] | None:
    with SessionLocal() as session:
        decision = session.get(Decision, decision_id)
        if decision is None:
            return None
        result = _decision_dict(decision)
        instrument = session.get(Instrument, decision.instrument_id)
        result["symbol"] = instrument.symbol if instrument else None
        result["order"] = _paper_order_dict(
            session.execute(
                select(PaperOrder).where(PaperOrder.decision_id == decision_id)
            ).scalar_one_or_none()
        )
        return result


def get_decisions_for_cycle(
    cycle_id: int,
    *,
    statuses: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    statement = (
        select(Decision, Instrument)
        .join(Instrument, Decision.instrument_id == Instrument.id)
        .where(Decision.cycle_id == cycle_id)
        .order_by(Decision.id)
    )
    if statuses:
        statement = statement.where(Decision.status.in_(statuses))

    with SessionLocal() as session:
        rows = session.execute(statement).all()
        return [
            {**_decision_dict(decision), "symbol": instrument.symbol}
            for decision, instrument in rows
        ]


def transition_decision(
    decision_id: int,
    new_status: str,
    *,
    risk_validation: dict[str, Any] | None = None,
    rejection_reason: str | None = None,
    execution_status: str | None = None,
    risk_snapshot_id: int | None = None,
) -> dict[str, Any]:
    """Apply a valid decision lifecycle transition within one transaction."""
    with SessionLocal.begin() as session:
        decision = session.get(Decision, decision_id)
        if decision is None:
            raise ValueError(f"Decision {decision_id} does not exist")
        if new_status != decision.status and new_status not in _DECISION_TRANSITIONS[
            decision.status
        ]:
            raise ValueError(
                f"Invalid decision transition {decision.status} -> {new_status}"
            )

        decision.status = new_status
        decision.updated_at = _now()
        if risk_validation is not None:
            decision.risk_validation = risk_validation
        if rejection_reason is not None:
            decision.risk_rejection_reason = rejection_reason
        if execution_status is not None:
            decision.execution_status = execution_status
        if risk_snapshot_id is not None:
            decision.risk_snapshot_id = risk_snapshot_id
        session.flush()
        return _decision_dict(decision)


def create_paper_order(
    decision_id: int,
    *,
    symbol: str,
    client_order_id: str,
) -> dict[str, Any]:
    """Create the local idempotency record before contacting Alpaca."""
    with SessionLocal.begin() as session:
        decision = session.get(Decision, decision_id)
        if decision is None:
            raise ValueError(f"Decision {decision_id} does not exist")
        if (
            decision.status != "approved"
            or not decision.risk_validation
            or not decision.risk_validation.get("approved")
            or decision.decision_type not in {"BUY", "SELL"}
        ):
            raise ValueError("Only persisted, risk-approved orders may be submitted")

        existing = session.execute(
            select(PaperOrder).where(PaperOrder.decision_id == decision_id)
        ).scalar_one_or_none()
        if existing is not None:
            return _paper_order_dict(existing)

        now = _now()
        order = PaperOrder(
            decision_id=decision_id,
            client_order_id=client_order_id,
            symbol=symbol,
            side=decision.decision_type.lower(),
            order_type="market",
            requested_quantity=decision.intended_position_size,
            status="pending_submission",
            filled_quantity=0,
            updated_at=now,
        )
        session.add(order)
        session.flush()
        decision.execution_status = "pending_submission"
        decision.updated_at = now
        return _paper_order_dict(order)


def get_paper_order(order_id: int) -> dict[str, Any] | None:
    with SessionLocal() as session:
        order = session.get(PaperOrder, order_id)
        return _paper_order_dict(order) if order else None


def get_paper_order_for_decision(decision_id: int) -> dict[str, Any] | None:
    with SessionLocal() as session:
        order = session.execute(
            select(PaperOrder).where(PaperOrder.decision_id == decision_id)
        ).scalar_one_or_none()
        return _paper_order_dict(order) if order else None


def mark_submission_attempted(order_id: int) -> dict[str, Any]:
    """Persist the attempt marker before the broker submission request."""
    with SessionLocal.begin() as session:
        order = session.get(PaperOrder, order_id)
        if order is None:
            raise ValueError(f"Paper order {order_id} does not exist")
        if order.status != "pending_submission":
            raise ValueError(
                f"Cannot start a submission attempt for {order.status} order"
            )
        if order.submission_attempted_at is not None:
            raise ValueError("Paper order submission was already attempted")
        order.submission_attempted_at = _now()
        order.updated_at = order.submission_attempted_at
        session.flush()
        return _paper_order_dict(order)


def get_orders_for_reconciliation() -> list[dict[str, Any]]:
    with SessionLocal() as session:
        orders = session.execute(
            select(PaperOrder)
            .where(
                PaperOrder.status.in_(
                    (
                        "pending_submission",
                        "submission_unknown",
                        "submitted",
                        "partially_filled",
                    )
                )
            )
            .order_by(PaperOrder.id)
        ).scalars().all()
        return [_paper_order_dict(order) for order in orders]


def mark_submission_unknown(order_id: int, error_message: str) -> dict[str, Any]:
    with SessionLocal.begin() as session:
        order = session.get(PaperOrder, order_id)
        if order is None:
            raise ValueError(f"Paper order {order_id} does not exist")
        if "submission_unknown" not in _ORDER_TRANSITIONS[order.status]:
            raise ValueError(f"Cannot mark {order.status} order as unknown")
        now = _now()
        order.status = "submission_unknown"
        order.error_message = error_message[:1000]
        order.submission_attempted_at = order.submission_attempted_at or now
        order.updated_at = now
        decision = session.get(Decision, order.decision_id)
        decision.execution_status = "submission_unknown"
        decision.updated_at = now
        session.flush()
        return _paper_order_dict(order)


def mark_submission_rejected(order_id: int, error_message: str) -> dict[str, Any]:
    """Persist a definitive broker rejection without inventing a broker order ID."""
    with SessionLocal.begin() as session:
        order = session.get(PaperOrder, order_id)
        if order is None:
            raise ValueError(f"Paper order {order_id} does not exist")
        if order.status != "pending_submission":
            raise ValueError(
                f"Cannot reject a {order.status} order as a submission"
            )
        now = _now()
        order.status = "rejected"
        order.error_message = error_message[:1000]
        order.submission_attempted_at = order.submission_attempted_at or now
        order.updated_at = now
        decision = session.get(Decision, order.decision_id)
        if decision.status != "failed":
            if "failed" not in _DECISION_TRANSITIONS[decision.status]:
                raise ValueError(
                    f"Cannot mark {decision.status} decision as failed"
                )
            decision.status = "failed"
        decision.execution_status = "rejected"
        decision.updated_at = now
        session.flush()
        return _paper_order_dict(order)


def update_paper_order(
    order_id: int,
    *,
    broker_order_id: str,
    status: str,
    filled_quantity: float,
    filled_average_price: float | None,
    broker_payload: dict[str, Any],
) -> dict[str, Any]:
    """Reconcile broker order state and persist incremental fill snapshots."""
    if not isinstance(broker_payload, dict):
        raise TypeError("broker_payload must be a dictionary")
    json.dumps(broker_payload, allow_nan=False)
    if (
        isinstance(filled_quantity, bool)
        or not isinstance(filled_quantity, (int, float))
        or not math.isfinite(filled_quantity)
        or filled_quantity < 0
    ):
        raise ValueError("filled_quantity must be a non-negative finite number")
    if filled_average_price is not None and (
        isinstance(filled_average_price, bool)
        or not isinstance(filled_average_price, (int, float))
        or not math.isfinite(filled_average_price)
        or filled_average_price <= 0
    ):
        raise ValueError("filled_average_price must be a positive finite number")
    if not isinstance(broker_order_id, str) or not broker_order_id.strip():
        raise ValueError("broker_order_id must be a non-empty string")

    with SessionLocal.begin() as session:
        order = session.get(PaperOrder, order_id)
        if order is None:
            raise ValueError(f"Paper order {order_id} does not exist")
        if status not in _ORDER_TRANSITIONS[order.status]:
            raise ValueError(f"Invalid order transition {order.status} -> {status}")
        if filled_quantity < order.filled_quantity:
            raise ValueError("Broker filled quantity cannot move backwards")

        previous_quantity = order.filled_quantity
        previous_average = order.filled_average_price or 0.0
        now = _now()
        if filled_quantity > previous_quantity:
            if filled_average_price is None or filled_average_price <= 0:
                raise ValueError("A filled order must include its average fill price")
            fill_quantity = filled_quantity - previous_quantity
            cumulative_notional = filled_quantity * filled_average_price
            previous_notional = previous_quantity * previous_average
            fill_price = (cumulative_notional - previous_notional) / fill_quantity
            if fill_price <= 0:
                raise ValueError("Calculated incremental fill price must be positive")
            sequence = session.execute(
                select(func.coalesce(func.max(PaperFill.fill_sequence), 0)).where(
                    PaperFill.order_id == order_id
                )
            ).scalar_one() + 1
            session.add(
                PaperFill(
                    order_id=order_id,
                    fill_sequence=sequence,
                    filled_at=broker_payload.get("filled_at") or now,
                    quantity=fill_quantity,
                    price=fill_price,
                    fee=None,
                )
            )

        order.status = status
        order.broker_order_id = broker_order_id
        order.filled_quantity = filled_quantity
        order.filled_average_price = filled_average_price
        order.broker_payload = broker_payload
        order.error_message = None
        order.submitted_at = order.submitted_at or broker_payload.get("submitted_at")
        order.updated_at = now

        decision = session.get(Decision, order.decision_id)
        decision_status = {
            "submitted": "submitted",
            "partially_filled": "partially_filled",
            "filled": "filled",
            "cancelled": "cancelled",
            "rejected": "failed",
            "failed": "failed",
        }[status]
        if decision_status != decision.status:
            if decision_status not in _DECISION_TRANSITIONS[decision.status]:
                raise ValueError(
                    f"Invalid decision transition "
                    f"{decision.status} -> {decision_status}"
                )
            decision.status = decision_status
        decision.execution_status = status
        decision.updated_at = now
        session.flush()
        return _paper_order_dict(order)


def _paper_order_dict(order: PaperOrder | None) -> dict[str, Any] | None:
    if order is None:
        return None
    return {
        "id": order.id,
        "decision_id": order.decision_id,
        "client_order_id": order.client_order_id,
        "broker_order_id": order.broker_order_id,
        "symbol": order.symbol,
        "side": order.side,
        "order_type": order.order_type,
        "requested_quantity": order.requested_quantity,
        "status": order.status,
        "filled_quantity": order.filled_quantity,
        "filled_average_price": order.filled_average_price,
        "submission_attempted_at": order.submission_attempted_at,
        "submitted_at": order.submitted_at,
        "updated_at": order.updated_at,
        "broker_payload": order.broker_payload,
        "error_message": order.error_message,
    }
