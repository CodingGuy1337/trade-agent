"""Fail-closed Alpaca paper-account snapshots and order reconciliation."""

import logging
import os
from typing import Any

from alpaca.common.enums import BaseURL
from alpaca.common.exceptions import APIError
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest, MarketOrderRequest

from src.storage.decisions import (
    create_paper_order,
    get_orders_for_reconciliation,
    get_paper_order_for_decision,
    mark_submission_attempted,
    mark_submission_rejected,
    mark_submission_unknown,
    save_portfolio_snapshot,
    update_paper_order,
)

logger = logging.getLogger(__name__)


def execution_enabled() -> bool:
    """Return whether paper-order submission was explicitly enabled."""
    raw = os.getenv("TRADE_AGENT_PAPER_EXECUTION_ENABLED", "false").strip().lower()
    if raw not in {"true", "false"}:
        raise ValueError(
            "TRADE_AGENT_PAPER_EXECUTION_ENABLED must be 'true' or 'false'"
        )
    return raw == "true"


def create_paper_trading_client() -> TradingClient:
    """Create a client pinned to Alpaca's paper endpoint."""
    api_key = os.getenv("ALPACA_PAPER_API_KEY")
    secret_key = os.getenv("ALPACA_PAPER_SECRET_KEY")
    if not api_key or not secret_key:
        raise ValueError(
            "ALPACA_PAPER_API_KEY and ALPACA_PAPER_SECRET_KEY are required "
            "for paper-account integration"
        )
    return TradingClient(api_key, secret_key, paper=True)


def _value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _number(value: Any, field: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Alpaca returned invalid {field}") from error
    if result != result or result in (float("inf"), float("-inf")):
        raise ValueError(f"Alpaca returned non-finite {field}")
    return result


def _order_payload(order: Any) -> dict[str, Any]:
    if hasattr(order, "model_dump"):
        payload = order.model_dump(mode="json")
    elif isinstance(order, dict):
        payload = order
    else:
        payload = {
            name: getattr(order, name)
            for name in (
                "id",
                "client_order_id",
                "symbol",
                "side",
                "type",
                "status",
                "qty",
                "notional",
                "limit_price",
                "filled_qty",
                "filled_avg_price",
                "submitted_at",
                "filled_at",
            )
            if hasattr(order, name)
        }
    return {
        key: _value(value)
        for key, value in payload.items()
        if value is None or isinstance(value, (str, int, float, bool, list, dict))
    }


def _order_status(order: Any) -> str:
    raw = order.get("status") if isinstance(order, dict) else order.status
    status = str(_value(raw)).lower()
    status_map = {
        "accepted_for_bidding": "submitted",
        "new": "submitted",
        "pending_new": "submitted",
        "accepted": "submitted",
        "partially_filled": "partially_filled",
        "filled": "filled",
        "canceled": "cancelled",
        "cancelled": "cancelled",
        "rejected": "rejected",
        "expired": "cancelled",
        "done_for_day": "submitted",
        "pending_cancel": "submitted",
        "pending_replace": "submitted",
        "replaced": "cancelled",
        "stopped": "cancelled",
        "suspended": "submitted",
        "calculated": "submitted",
    }
    if status not in status_map:
        raise ValueError(f"Unsupported Alpaca order status: {status}")
    return status_map[status]


class PaperExecutionService:
    """Reads and reconciles an Alpaca paper account; never targets live trading."""

    def __init__(self, client: Any | None = None) -> None:
        self.client = client if client is not None else create_paper_trading_client()
        self._verify_paper_endpoint()
        self.verify_account()

    def _verify_paper_endpoint(self) -> None:
        if getattr(self.client, "_base_url", None) != BaseURL.TRADING_PAPER:
            raise RuntimeError("Trading client is not configured for Alpaca paper")

    def verify_account(self) -> dict[str, Any]:
        """Verify account identity and trading availability on the paper endpoint."""
        self._verify_paper_endpoint()
        account = self.client.get_account()
        status = str(_value(getattr(account, "status", ""))).lower()
        if status != "active":
            raise RuntimeError(f"Alpaca paper account is not active (status={status})")
        if getattr(account, "trading_blocked", False) or getattr(
            account, "account_blocked", False
        ):
            raise RuntimeError("Alpaca paper account is blocked from trading")
        return {
            "account_id": str(account.id),
            "equity": _number(account.equity, "account equity"),
            "portfolio_value": _number(
                getattr(account, "portfolio_value", account.equity),
                "portfolio value",
            ),
            "cash": _number(account.cash, "account cash"),
            "buying_power": _number(account.buying_power, "buying power"),
            "currency": str(getattr(account, "currency", None) or "USD"),
        }

    def _open_orders(self) -> list[dict[str, Any]]:
        orders = self.client.get_orders(
            GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=500)
        )
        if len(orders) >= 500:
            raise RuntimeError(
                "Alpaca returned the maximum supported open-order count; "
                "the full order set cannot be confirmed safely"
            )
        return [
            {
                "broker_order_id": str(order.id),
                "client_order_id": str(order.client_order_id),
                "symbol": str(order.symbol).upper(),
                "side": str(_value(order.side)).lower(),
                "status": str(_value(order.status)).lower(),
                "quantity": (
                    _number(order.qty, "open-order quantity")
                    if order.qty is not None
                    else None
                ),
                "notional": (
                    _number(order.notional, "open-order notional")
                    if order.notional is not None
                    else None
                ),
                "limit_price": (
                    _number(order.limit_price, "open-order limit price")
                    if order.limit_price is not None
                    else None
                ),
            }
            for order in orders
        ]

    def capture_portfolio(
        self,
        cycle_id: int,
        *,
        capture_phase: str,
    ) -> dict[str, Any]:
        """Fetch current paper account data and persist an immutable snapshot."""
        account = self.verify_account()
        raw_positions = self.client.get_all_positions()
        positions = []
        for position in raw_positions:
            quantity = _number(position.qty, "position quantity")
            side = str(_value(getattr(position, "side", "long"))).lower()
            if side == "short":
                quantity = -abs(quantity)
            positions.append({
                "symbol": str(position.symbol).upper(),
                "asset_class": str(_value(position.asset_class)).lower(),
                "quantity": quantity,
                "average_entry_price": _number(
                    position.avg_entry_price,
                    "position average entry price",
                ),
                "current_price": _number(position.current_price, "position price"),
                "market_value": _number(position.market_value, "position value"),
                "unrealized_pl": _number(position.unrealized_pl, "unrealized P/L"),
            })
        open_orders = self._open_orders()
        return save_portfolio_snapshot(
            cycle_id=cycle_id,
            capture_phase=capture_phase,
            account=account,
            positions=positions,
            open_orders=open_orders,
        )

    def _lookup_order(self, client_order_id: str) -> Any | None:
        try:
            return self.client.get_order_by_client_id(client_order_id)
        except APIError as error:
            if error.status_code == 404:
                return None
            raise

    def _reconcile_one(self, local_order: dict[str, Any]) -> dict[str, Any] | None:
        if local_order["broker_order_id"]:
            broker_order = self.client.get_order_by_id(local_order["broker_order_id"])
        else:
            broker_order = self._lookup_order(local_order["client_order_id"])
        if broker_order is None:
            if local_order["submission_attempted_at"]:
                return mark_submission_unknown(
                    local_order["id"],
                    "Order was not found by client ID after a submission attempt; "
                    "automatic resubmission is disabled.",
                )
            return local_order
        return self._persist_broker_order(local_order["id"], broker_order)

    def reconcile_open_orders(self) -> list[dict[str, Any]]:
        """Refresh all non-terminal local order records from Alpaca."""
        self._verify_paper_endpoint()
        results = []
        for local_order in get_orders_for_reconciliation():
            try:
                reconciled = self._reconcile_one(local_order)
            except Exception:
                logger.exception(
                    "Could not reconcile paper order id=%s client_order_id=%s",
                    local_order["id"],
                    local_order["client_order_id"],
                )
                raise
            if reconciled is not None:
                results.append(reconciled)
        return results

    def _persist_broker_order(self, local_order_id: int, broker_order: Any) -> dict[str, Any]:
        payload = _order_payload(broker_order)
        order_id = payload.get("id")
        if order_id is None:
            raise ValueError("Alpaca order response did not include an order ID")
        return update_paper_order(
            local_order_id,
            broker_order_id=str(order_id),
            status=_order_status(broker_order),
            filled_quantity=_number(
                payload.get("filled_qty") or 0,
                "filled quantity",
            ),
            filled_average_price=(
                _number(payload["filled_avg_price"], "average fill price")
                if payload.get("filled_avg_price") is not None
                else None
            ),
            broker_payload=payload,
        )

    def submit_approved_decision(self, decision: dict[str, Any]) -> dict[str, Any]:
        """Submit a risk-approved decision once, with persisted idempotency first."""
        if not execution_enabled():
            raise RuntimeError("Paper execution is disabled")
        if decision["decision_type"] not in {"BUY", "SELL"}:
            raise ValueError("Only BUY or SELL decisions create broker orders")

        self.verify_account()
        client_order_id = f"tradeagent-d{decision['id']}"
        existing_order = get_paper_order_for_decision(decision["id"])
        if existing_order is not None:
            if existing_order["status"] in {
                "filled",
                "cancelled",
                "rejected",
                "failed",
            }:
                return existing_order
            reconciled = self._reconcile_one(existing_order)
            if reconciled and reconciled["status"] not in {
                "pending_submission",
                "submission_unknown",
            }:
                return reconciled
            raise RuntimeError(
                "An order record already exists; it was not resubmitted"
            )
        if decision.get("status") != "approved" or not decision.get(
            "risk_validation", {}
        ).get("approved"):
            raise ValueError("Only persisted, risk-approved decisions may be submitted")

        local_order = create_paper_order(
            decision["id"],
            symbol=decision["symbol"],
            client_order_id=client_order_id,
        )

        if local_order["status"] != "pending_submission":
            reconciled = self._reconcile_one(local_order)
            if reconciled and reconciled["status"] != "submission_unknown":
                return reconciled
            raise RuntimeError(
                "An order record already exists; it was not resubmitted"
            )

        existing = self._lookup_order(client_order_id)
        if existing is not None:
            return self._persist_broker_order(local_order["id"], existing)
        if local_order["submission_attempted_at"]:
            unknown = mark_submission_unknown(
                local_order["id"],
                "Previous submission attempt was not found by client ID; "
                "automatic resubmission is disabled.",
            )
            raise RuntimeError(
                f"Paper order {unknown['id']} remains in submission_unknown state"
            )

        marked = mark_submission_attempted(local_order["id"])
        request = MarketOrderRequest(
            symbol=decision["symbol"],
            qty=decision["intended_position_size"],
            side=decision["decision_type"].lower(),
            time_in_force="gtc",
            client_order_id=client_order_id,
        )
        try:
            broker_order = self.client.submit_order(request)
        except Exception as submit_error:
            try:
                broker_order = self._lookup_order(client_order_id)
            except Exception as lookup_error:
                mark_submission_unknown(
                    marked["id"],
                    f"Submission failed ({type(submit_error).__name__}); "
                    f"reconciliation failed ({type(lookup_error).__name__}).",
                )
                raise RuntimeError(
                    "Paper order submission outcome is unknown; it will not be "
                    "resubmitted automatically"
                ) from submit_error
            if broker_order is None:
                status_code = (
                    submit_error.status_code
                    if isinstance(submit_error, APIError)
                    else None
                )
                if (
                    isinstance(status_code, int)
                    and 400 <= status_code < 500
                    and status_code not in {408, 409}
                ):
                    mark_submission_rejected(
                        marked["id"],
                        f"Alpaca rejected the order (HTTP {status_code}).",
                    )
                    raise RuntimeError(
                        f"Alpaca rejected the paper order (HTTP {status_code})"
                    ) from submit_error
                mark_submission_unknown(
                    marked["id"],
                    f"Submission raised {type(submit_error).__name__}; "
                    "the broker did not return the order by client ID.",
                )
                raise RuntimeError(
                    "Paper order submission outcome is unknown; it will not be "
                    "resubmitted automatically"
                ) from submit_error
        return self._persist_broker_order(marked["id"], broker_order)
