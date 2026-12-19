"""Forecast evaluation metrics.

These functions are deliberately pure: they calculate metrics from evaluated
MarketHypothesis dictionaries and never modify stored predictions.
"""

from __future__ import annotations

import math
from statistics import mean
from typing import Any, Iterable


def _evaluated_rows(
    hypotheses: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep records with the fields needed for outcome evaluation."""
    rows = []
    for item in hypotheses:
        if item.get("status") != "evaluated":
            continue

        actual_return = item.get("actual_return")
        predicted_return = item.get("predicted_return")
        direction_correct = item.get("direction_correct")

        if (
            isinstance(actual_return, (int, float))
            and not isinstance(actual_return, bool)
            and math.isfinite(actual_return)
            and isinstance(predicted_return, (int, float))
            and not isinstance(predicted_return, bool)
            and math.isfinite(predicted_return)
            and isinstance(direction_correct, bool)
        ):
            rows.append(item)

    return rows


def evaluate_forecasts(
    hypotheses: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Calculate aggregate forecast performance.

    `prediction_error` in storage is actual_return - predicted_return.
    If it is absent, this function calculates the same quantity itself.
    Directional accuracy includes neutral forecasts, using the direction
    classification already attached by the storage layer.
    """
    rows = _evaluated_rows(hypotheses)

    if not rows:
        return {
            "sample_size": 0,
            "status": "insufficient_data",
            "directional_accuracy": None,
            "mean_absolute_error": None,
            "root_mean_squared_error": None,
            "mean_prediction_error": None,
            "mean_confidence": None,
        }

    errors = []
    confidences = []

    for item in rows:
        error = item.get("prediction_error")
        if not isinstance(error, (int, float)) or not math.isfinite(error):
            error = item["actual_return"] - item["predicted_return"]
        errors.append(float(error))

        confidence = item.get("confidence")
        if (
            isinstance(confidence, (int, float))
            and not isinstance(confidence, bool)
            and math.isfinite(confidence)
            and 0 <= confidence <= 1
        ):
            confidences.append(float(confidence))

    accuracy = sum(item["direction_correct"] for item in rows) / len(rows)

    return {
        "sample_size": len(rows),
        "status": "success",
        "directional_accuracy": accuracy,
        "mean_absolute_error": mean(abs(error) for error in errors),
        "root_mean_squared_error": math.sqrt(
            mean(error * error for error in errors)
        ),
        "mean_prediction_error": mean(errors),
        "mean_confidence": mean(confidences) if confidences else None,
    }
