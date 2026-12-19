"""Agent-facing decision proposal tools; these never submit broker orders."""

from contextvars import ContextVar, Token
from datetime import datetime, timezone
import math
from typing import Any

from strands import tool

from src.decision.schemas import DecisionProposal
from src.storage.decisions import create_decision
from src.storage.instruments import ensure_instrument

_CYCLE_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar(
    "trade_agent_decision_cycle",
    default=None,
)


def set_decision_cycle_context(
    *,
    cycle_id: int,
    portfolio_snapshot: dict[str, Any] | None,
) -> Token:
    """Bind internal cycle and portfolio context without exposing it to the model."""
    return _CYCLE_CONTEXT.set({
        "cycle_id": cycle_id,
        "portfolio_snapshot": portfolio_snapshot,
    })


def reset_decision_cycle_context(token: Token) -> None:
    """Restore the previous cycle context after agent reasoning completes."""
    _CYCLE_CONTEXT.reset(token)


@tool
def propose_trade_decision(
    symbol: str,
    decision_type: str,
    confidence: float,
    rationale: str,
    hypothesis_id: int | None = None,
    intended_position_size: float | None = None,
    intended_order_type: str | None = None,
    expected_return: float | None = None,
    expected_horizon_periods: int | None = None,
) -> dict[str, Any]:
    """Persist a validated decision proposal; this tool cannot place orders."""
    cycle_context = _CYCLE_CONTEXT.get()
    if cycle_context is None:
        raise RuntimeError("Decision proposals are only available during an agent cycle")

    proposal = DecisionProposal.model_validate({
        "symbol": symbol,
        "decision_type": decision_type,
        "hypothesis_id": hypothesis_id,
        "confidence": confidence,
        "intended_position_size": intended_position_size,
        "intended_order_type": intended_order_type,
        "expected_return": expected_return,
        "expected_horizon_periods": expected_horizon_periods,
        "rationale": rationale,
    })

    from src.market.state_estimator import get_market_state

    market_state = get_market_state(symbol=proposal.symbol)
    if (
        market_state.get("status") != "success"
        or str(market_state.get("symbol", "")).upper() != proposal.symbol
    ):
        raise ValueError(
            "Cannot save a decision without matching structured market state"
        )
    price = market_state.get("price", {}).get("latest")
    timestamp = market_state.get("timestamp")
    if (
        not isinstance(price, (int, float))
        or isinstance(price, bool)
        or not math.isfinite(price)
        or price <= 0
        or not isinstance(timestamp, str)
        or not timestamp.strip()
    ):
        raise ValueError("Structured market state lacks a valid reference price or time")
    try:
        reference_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("Structured market state contains an invalid timestamp") from error
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=timezone.utc)
    timestamp = reference_time.astimezone(timezone.utc).isoformat()

    ensure_instrument(
        proposal.symbol,
        asset_class="crypto" if "/" in proposal.symbol else "equity",
    )
    portfolio = cycle_context["portfolio_snapshot"]
    decision = create_decision(
        cycle_id=cycle_context["cycle_id"],
        proposal=proposal.model_dump(),
        reference_price=float(price),
        reference_timestamp=timestamp,
        supporting_state=market_state,
        portfolio_snapshot_id=portfolio.get("id") if portfolio else None,
    )
    return {
        "saved": True,
        "decision": decision,
        "note": "This proposal is not an order and does not authorize trading.",
    }
