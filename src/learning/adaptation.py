"""Bounded, evidence-gated confidence adaptation.

This first version does not rewrite prompts, indicators, model weights, or
historical records. It produces a small proposed confidence offset that the
agent can consume explicitly. Insufficient samples produce no adjustment.
"""

from __future__ import annotations

import math
from typing import Any

from src.storage.hypotheses import get_evaluated_market_hypotheses
from src.learning.calibration import calculate_calibration


def recommend_adjustment(
    *,
    symbol: str | None = None,
    history_limit: int = 500,
    min_samples: int = 30,
    max_abs_offset: float = 0.10,
    smoothing: float = 0.25,
) -> dict[str, Any]:
    """Recommend a bounded additive confidence correction.

    Example: an offset of -0.03 means a future stated confidence of 0.60
    would be adjusted to 0.57. The correction is based on observed accuracy
    minus mean stated confidence, then damped by `smoothing`.

    This is intentionally conservative and is not a trading signal.
    """
    if not isinstance(history_limit, int) or isinstance(history_limit, bool) or history_limit <= 0:
        raise ValueError("history_limit must be a positive integer")
    if not isinstance(min_samples, int) or isinstance(min_samples, bool) or min_samples <= 0:
        raise ValueError("min_samples must be a positive integer")
    if (
        not isinstance(max_abs_offset, (int, float))
        or isinstance(max_abs_offset, bool)
        or not math.isfinite(max_abs_offset)
        or not 0 <= max_abs_offset <= 0.25
    ):
        raise ValueError("max_abs_offset must be between 0 and 0.25")
    if (
        not isinstance(smoothing, (int, float))
        or isinstance(smoothing, bool)
        or not math.isfinite(smoothing)
        or not 0 < smoothing <= 1
    ):
        raise ValueError("smoothing must be greater than 0 and at most 1")

    history = get_evaluated_market_hypotheses(
        symbol=symbol,
        limit=history_limit,
    )
    calibration = calculate_calibration(history)
    sample_size = calibration["sample_size"]

    if sample_size < min_samples:
        return {
            "status": "insufficient_data",
            "symbol": symbol,
            "sample_size": sample_size,
            "required_samples": min_samples,
            "confidence_offset": 0.0,
            "applied": False,
            "reason": "Not enough evaluated predictions to justify adaptation.",
        }

    observed_accuracy = calibration["observed_accuracy"]
    mean_confidence = calibration["mean_confidence"]
    raw_gap = observed_accuracy - mean_confidence
    proposed = max(
        -float(max_abs_offset),
        min(float(max_abs_offset), raw_gap * float(smoothing)),
    )

    return {
        "status": "recommendation_ready",
        "symbol": symbol,
        "sample_size": sample_size,
        "observed_accuracy": observed_accuracy,
        "mean_confidence": mean_confidence,
        "calibration_gap": raw_gap,
        "confidence_offset": proposed,
        "applied": False,
        "reason": (
            "This is a bounded recommendation only. The caller must explicitly "
            "choose whether and how to use it."
        ),
    }


def apply_confidence_adjustment(
    confidence: float,
    adjustment: dict[str, Any],
) -> float:
    """Apply a previously computed additive offset and clamp to [0, 1]."""
    if (
        not isinstance(confidence, (int, float))
        or isinstance(confidence, bool)
        or not math.isfinite(confidence)
        or not 0 <= confidence <= 1
    ):
        raise ValueError("confidence must be a finite number between 0 and 1")

    offset = adjustment.get("confidence_offset", 0.0)
    if (
        not isinstance(offset, (int, float))
        or isinstance(offset, bool)
        or not math.isfinite(offset)
    ):
        raise ValueError("adjustment must contain a finite confidence_offset")

    return max(0.0, min(1.0, float(confidence) + float(offset)))
