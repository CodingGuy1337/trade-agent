from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


DecisionType = Literal["BUY", "SELL", "HOLD", "REJECT"]


class DecisionProposal(BaseModel):
    """Validated LLM proposal; contains no broker submission capability."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    symbol: str
    decision_type: DecisionType
    hypothesis_id: int | None = Field(default=None, gt=0)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    intended_position_size: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    intended_order_type: Literal["market"] | None = None
    expected_return: float | None = Field(default=None, allow_inf_nan=False)
    expected_horizon_periods: int | None = Field(default=None, gt=0)
    rationale: str = Field(min_length=1, max_length=4000)

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("symbol must be a non-empty string")
        return normalized

    @field_validator("rationale")
    @classmethod
    def require_rationale(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("rationale must not be blank")
        return value

    @model_validator(mode="after")
    def validate_action_fields(self) -> "DecisionProposal":
        is_order = self.decision_type in {"BUY", "SELL"}
        order_values = (
            self.intended_position_size,
            self.intended_order_type,
        )
        if is_order:
            if any(value is None for value in order_values):
                raise ValueError(
                    "BUY and SELL require a position size and market order type"
                )
            if self.hypothesis_id is None:
                raise ValueError("BUY and SELL require an associated hypothesis")
            if self.expected_return is None or self.expected_horizon_periods is None:
                raise ValueError(
                    "BUY and SELL require an expected return and horizon"
                )
        elif any(value is not None for value in order_values):
            raise ValueError("HOLD and REJECT must not include order fields")
        return self


class RiskResult(BaseModel):
    """Structured risk validation result persisted with the decision."""

    model_config = ConfigDict(extra="forbid")

    approved: bool
    checked_at: str
    checks: dict[str, bool]
    reasons: list[str]
    snapshot_id: int | None = None
    limits: dict[str, float | int | bool]
    context: dict[str, Any] = Field(default_factory=dict)
