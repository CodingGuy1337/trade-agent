"""Confidence calibration for TradeAgent forecasts."""

from __future__ import annotations

import math
from typing import Any, Iterable

from src.learning.evaluation import _evaluated_rows


def calculate_calibration(
    hypotheses: Iterable[dict[str, Any]],
    *,
    bins: int = 5,
) -> dict[str, Any]:
    """Compare stated confidence with the observed fraction of correct calls.

    Confidence is interpreted as the agent's estimated probability that its
    predicted direction (including neutral) will be classified correctly.
    The Brier score is the mean squared difference between confidence and
    the binary correctness outcome. Lower is better; zero is perfect.

    Reliability bins are descriptive and should not be over-interpreted when
    each bin contains very few predictions.
    """
    if not isinstance(bins, int) or isinstance(bins, bool) or bins < 2:
        raise ValueError("bins must be an integer of at least 2")

    rows = _evaluated_rows(hypotheses)
    usable = []

    for item in rows:
        confidence = item.get("confidence")
        if (
            isinstance(confidence, (int, float))
            and not isinstance(confidence, bool)
            and math.isfinite(confidence)
            and 0 <= confidence <= 1
        ):
            usable.append((float(confidence), float(item["direction_correct"])))

    if not usable:
        return {
            "status": "insufficient_data",
            "sample_size": 0,
            "mean_confidence": None,
            "observed_accuracy": None,
            "brier_score": None,
            "reliability_bins": [],
        }

    brier = sum((confidence - correct) ** 2 for confidence, correct in usable)
    brier /= len(usable)

    reliability_bins = []
    for index in range(bins):
        lower = index / bins
        upper = (index + 1) / bins

        # Include confidence=1.0 in the final bin.
        members = [
            (confidence, correct)
            for confidence, correct in usable
            if lower <= confidence < upper
            or (index == bins - 1 and confidence == 1.0)
        ]

        if members:
            reliability_bins.append({
                "lower_bound": lower,
                "upper_bound": upper,
                "count": len(members),
                "mean_confidence": sum(x[0] for x in members) / len(members),
                "observed_accuracy": sum(x[1] for x in members) / len(members),
            })

    return {
        "status": "success",
        "sample_size": len(usable),
        "mean_confidence": sum(x[0] for x in usable) / len(usable),
        "observed_accuracy": sum(x[1] for x in usable) / len(usable),
        "brier_score": brier,
        "reliability_bins": reliability_bins,
    }
