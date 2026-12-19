import math
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.storage.database import get_latest_observation
from src.storage.decisions import get_orders_for_reconciliation
from src.decision.schemas import RiskResult


@dataclass(frozen=True)
class RiskLimits:
    max_position_quantity: float = 0.01
    max_portfolio_exposure_usd: float = 250.0
    max_order_notional_usd: float = 100.0
    max_instrument_allocation: float = 0.25
    max_market_data_age_seconds: int = 600

    @classmethod
    def from_env(cls) -> "RiskLimits":
        return cls(
            max_position_quantity=_positive_float(
                "TRADE_AGENT_RISK_MAX_POSITION_QUANTITY",
                0.01,
            ),
            max_portfolio_exposure_usd=_positive_float(
                "TRADE_AGENT_RISK_MAX_PORTFOLIO_EXPOSURE_USD",
                250.0,
            ),
            max_order_notional_usd=_positive_float(
                "TRADE_AGENT_RISK_MAX_ORDER_NOTIONAL_USD",
                100.0,
            ),
            max_instrument_allocation=_bounded_fraction(
                "TRADE_AGENT_RISK_MAX_INSTRUMENT_ALLOCATION",
                0.25,
            ),
            max_market_data_age_seconds=_positive_int(
                "TRADE_AGENT_RISK_MAX_MARKET_DATA_AGE_SECONDS",
                600,
            ),
        )

    def as_dict(self) -> dict[str, float | int]:
        return {
            "max_position_quantity": self.max_position_quantity,
            "max_portfolio_exposure_usd": self.max_portfolio_exposure_usd,
            "max_order_notional_usd": self.max_order_notional_usd,
            "max_instrument_allocation": self.max_instrument_allocation,
            "max_market_data_age_seconds": self.max_market_data_age_seconds,
        }


def _positive_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a positive number") from error
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number")
    return value


def _positive_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a positive integer") from error
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _bounded_fraction(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be in (0, 1]") from error
    if not math.isfinite(value) or not 0 < value <= 1:
        raise ValueError(f"{name} must be in (0, 1]")
    return value


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def validate_decision_risk(
    decision: dict[str, Any],
    portfolio: dict[str, Any] | None,
    *,
    limits: RiskLimits | None = None,
    now: datetime | None = None,
) -> RiskResult:
    """Validate a persisted proposal independently from the language model."""
    limits = limits or RiskLimits.from_env()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(timezone.utc)

    checks: dict[str, bool] = {}
    reasons: list[str] = []
    context: dict[str, Any] = {}

    if decision.get("decision_type") in {"HOLD", "REJECT"}:
        return RiskResult(
            approved=decision["decision_type"] == "HOLD",
            checked_at=now.isoformat(),
            checks={"no_order_required": True},
            reasons=[] if decision["decision_type"] == "HOLD" else [
                "The agent explicitly rejected this opportunity."
            ],
            snapshot_id=None,
            limits=limits.as_dict(),
        )

    if decision.get("decision_type") not in {"BUY", "SELL"}:
        reasons.append("Unsupported decision type.")
        checks["supported_decision_type"] = False
        return RiskResult(
            approved=False,
            checked_at=now.isoformat(),
            checks=checks,
            reasons=reasons,
            limits=limits.as_dict(),
        )

    if portfolio is None:
        return RiskResult(
            approved=False,
            checked_at=now.isoformat(),
            checks={"portfolio_available": False},
            reasons=["Current paper account and portfolio state is unavailable."],
            limits=limits.as_dict(),
        )

    latest_quote = get_latest_observation(decision["symbol"])
    quote_available = latest_quote is not None
    checks["market_quote_available"] = quote_available
    if not quote_available:
        reasons.append("No stored bid/ask quote is available for this instrument.")
        midpoint = None
    else:
        midpoint = latest_quote.get("midpoint")
        quote_timestamp = latest_quote.get("observed_at")
        try:
            age_seconds = (now - _timestamp(quote_timestamp)).total_seconds()
        except (TypeError, ValueError):
            age_seconds = float("inf")
        checks["market_data_fresh"] = (
            0 <= age_seconds <= limits.max_market_data_age_seconds
        )
        if not checks["market_data_fresh"]:
            reasons.append(
                f"Market quote is stale or future-dated ({age_seconds:.1f} seconds old)."
            )
        if (
            not isinstance(midpoint, (int, float))
            or isinstance(midpoint, bool)
            or not math.isfinite(midpoint)
            or midpoint <= 0
        ):
            checks["market_price_valid"] = False
            reasons.append("Current market midpoint is missing or invalid.")
            midpoint = None
        else:
            checks["market_price_valid"] = True

    quantity = decision.get("intended_position_size")
    quantity_valid = (
        isinstance(quantity, (int, float))
        and not isinstance(quantity, bool)
        and math.isfinite(quantity)
        and quantity > 0
    )
    checks["quantity_valid"] = quantity_valid
    if not quantity_valid:
        reasons.append("Order quantity must be a positive finite number.")

    if quantity_valid:
        checks["position_size_within_limit"] = (
            quantity <= limits.max_position_quantity
        )
        if not checks["position_size_within_limit"]:
            reasons.append("Order quantity exceeds the maximum position size.")

    notional = quantity * midpoint if quantity_valid and midpoint else None
    if notional is None:
        checks["order_notional_valid"] = False
        reasons.append("Order notional cannot be calculated from valid data.")
    else:
        checks["order_notional_valid"] = True
        checks["order_notional_within_limit"] = (
            notional <= limits.max_order_notional_usd
        )
        if not checks["order_notional_within_limit"]:
            reasons.append("Order notional exceeds the configured maximum.")

    positions = portfolio.get("positions")
    buying_power = portfolio.get("buying_power")
    equity = portfolio.get("equity")
    checks["portfolio_data_valid"] = isinstance(positions, list)
    if not isinstance(positions, list):
        reasons.append("Portfolio positions are unavailable.")
        positions = []
    valid_money = lambda value: (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )
    checks["buying_power_valid"] = valid_money(buying_power)
    checks["equity_valid"] = (
        valid_money(equity)
        and equity > 0
    )
    if not checks["buying_power_valid"] or not checks["equity_valid"]:
        reasons.append("Account buying power or equity is invalid.")

    current_position = next(
        (
            item
            for item in positions
            if item.get("symbol", "").upper() == decision["symbol"]
        ),
        None,
    )
    current_quantity = float(current_position["quantity"]) if current_position else 0.0
    current_instrument_value = (
        abs(float(current_position["market_value"]))
        if current_position
        else 0.0
    )
    existing_exposure = sum(
        abs(float(item.get("market_value", 0.0)))
        for item in positions
    )
    active_local_orders = get_orders_for_reconciliation()
    broker_orders = portfolio.get("open_orders")
    if not isinstance(broker_orders, list):
        broker_orders = []
        checks["open_orders_valid"] = False
        reasons.append("Broker open-order state is unavailable.")
    else:
        checks["open_orders_valid"] = True

    broker_client_ids = {
        str(order.get("client_order_id"))
        for order in broker_orders
        if order.get("client_order_id")
    }
    unresolved_local_orders = [
        order
        for order in active_local_orders
        if order["client_order_id"] not in broker_client_ids
    ]
    checks["local_orders_reconciled"] = not unresolved_local_orders
    if unresolved_local_orders:
        reasons.append(
            "At least one local order is not present in the broker's open-order "
            "snapshot; trading is blocked until it is reconciled."
        )

    if "no_open_same_instrument_order" not in checks:
        checks["no_open_same_instrument_order"] = True

    for broker_order in broker_orders:
        broker_symbol = str(broker_order.get("symbol") or "").upper()
        if broker_symbol == decision["symbol"]:
            checks["no_open_same_instrument_order"] = False
            if "An existing broker order is still open." not in reasons:
                reasons.append("An existing broker order is still open.")
        if str(broker_order.get("side") or "").lower() != "buy":
            continue
        order_notional = broker_order.get("notional")
        if order_notional is None:
            order_quantity = broker_order.get("quantity")
            reference = (
                midpoint if broker_symbol == decision["symbol"]
                else broker_order.get("limit_price")
            )
            if (
                isinstance(order_quantity, (int, float))
                and not isinstance(order_quantity, bool)
                and isinstance(reference, (int, float))
                and not isinstance(reference, bool)
                and math.isfinite(order_quantity)
                and math.isfinite(reference)
                and order_quantity > 0
                and reference > 0
            ):
                order_notional = order_quantity * reference
        if (
            not isinstance(order_notional, (int, float))
            or isinstance(order_notional, bool)
            or not math.isfinite(order_notional)
            or order_notional < 0
        ):
            checks["open_order_exposure_valued"] = False
            reasons.append(
                "An open buy order cannot be valued; portfolio exposure is "
                "unknown, so trading is blocked."
            )
        else:
            existing_exposure += order_notional
    if "open_order_exposure_valued" not in checks:
        checks["open_order_exposure_valued"] = True

    side = decision["decision_type"]
    if side == "BUY":
        if not checks["buying_power_valid"]:
            checks["sufficient_buying_power"] = False
        elif notional is not None:
            checks["sufficient_buying_power"] = notional <= buying_power
        if checks["buying_power_valid"] and not checks["sufficient_buying_power"]:
            reasons.append("Available buying power is insufficient.")
        projected_exposure = existing_exposure + (notional or 0.0)
        projected_instrument_value = current_instrument_value + (notional or 0.0)
    else:
        checks["sell_within_long_position"] = (
            quantity_valid and quantity <= current_quantity
        )
        if not checks["sell_within_long_position"]:
            reasons.append("SELL quantity would exceed the existing long position.")
        projected_exposure = max(0.0, existing_exposure - (notional or 0.0))
        projected_instrument_value = max(
            0.0,
            current_instrument_value - (notional or 0.0),
        )

    checks["portfolio_exposure_within_limit"] = (
        projected_exposure <= limits.max_portfolio_exposure_usd
    )
    if not checks["portfolio_exposure_within_limit"]:
        reasons.append("Projected portfolio exposure exceeds the configured maximum.")

    if checks["equity_valid"]:
        instrument_limit = equity * limits.max_instrument_allocation
        checks["instrument_allocation_within_limit"] = (
            projected_instrument_value <= instrument_limit
        )
        context["instrument_allocation_limit_usd"] = instrument_limit
        if not checks["instrument_allocation_within_limit"]:
            reasons.append("Projected instrument allocation exceeds its equity limit.")
    else:
        checks["instrument_allocation_within_limit"] = False

    context.update({
        "current_market_midpoint": midpoint,
        "order_notional_usd": notional,
        "current_position_quantity": current_quantity,
        "current_instrument_value_usd": current_instrument_value,
        "projected_portfolio_exposure_usd": projected_exposure,
    })
    return RiskResult(
        approved=all(checks.values()),
        checked_at=now.isoformat(),
        checks=checks,
        reasons=reasons,
        snapshot_id=portfolio.get("id"),
        limits=limits.as_dict(),
        context=context,
    )
