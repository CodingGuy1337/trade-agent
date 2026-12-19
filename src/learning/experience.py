"""Retrieve and organize persistent hypothesis experience."""

from __future__ import annotations

from typing import Any

from src.storage.hypotheses import (
    get_evaluated_market_hypotheses,
    get_pending_market_hypotheses,
)
from src.learning.evaluation import evaluate_forecasts
from src.learning.calibration import calculate_calibration


def get_experience_snapshot(
    *,
    symbol: str | None = None,
    history_limit: int = 200,
    pending_limit: int = 100,
) -> dict[str, Any]:
    """Load recent outcomes and pending forecasts from the existing database.

    The returned structure is suitable for analysis or for constructing a
    compact context message for the reasoning agent. It does not modify data.
    """
    if not isinstance(history_limit, int) or isinstance(history_limit, bool) or history_limit <= 0:
        raise ValueError("history_limit must be a positive integer")
    if not isinstance(pending_limit, int) or isinstance(pending_limit, bool) or pending_limit <= 0:
        raise ValueError("pending_limit must be a positive integer")

    evaluated = get_evaluated_market_hypotheses(
        symbol=symbol,
        limit=history_limit,
    )
    pending = get_pending_market_hypotheses(symbol)[:pending_limit]

    # Most recent outcomes first, matching the storage API ordering.
    return {
        "symbol": symbol,
        "evaluated_count": len(evaluated),
        "pending_count": len(pending),
        "performance": evaluate_forecasts(evaluated),
        "calibration": calculate_calibration(evaluated),
        "recent_evaluated": evaluated,
        "pending": pending,
    }


def build_experience_context(
    snapshot: dict[str, Any],
    *,
    recent_limit: int = 10,
) -> dict[str, Any]:
    """Create a compact, prompt-friendly summary without discarding the source snapshot."""
    if not isinstance(recent_limit, int) or isinstance(recent_limit, bool) or recent_limit <= 0:
        raise ValueError("recent_limit must be a positive integer")

    recent = snapshot.get("recent_evaluated", [])[:recent_limit]
    compact_history = []

    for item in recent:
        compact_history.append({
            "id": item.get("id"),
            "created_at": item.get("created_at"),
            "timeframe": item.get("timeframe"),
            "predicted_direction": item.get("predicted_direction"),
            "predicted_return": item.get("predicted_return"),
            "confidence": item.get("confidence"),
            "actual_direction": item.get("actual_direction"),
            "actual_return": item.get("actual_return"),
            "direction_correct": item.get("direction_correct"),
            "prediction_error": item.get("prediction_error"),
            "supporting_state": item.get("supporting_state"),
        })

    return {
        "symbol": snapshot.get("symbol"),
        "evaluated_count": snapshot.get("evaluated_count", 0),
        "pending_count": snapshot.get("pending_count", 0),
        "performance": snapshot.get("performance"),
        "calibration": snapshot.get("calibration"),
        "recent_history": compact_history,
    }
