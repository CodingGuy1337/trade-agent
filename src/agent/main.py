
import logging
import os
import json
import time

from dotenv import load_dotenv
from strands import Agent
from strands.models.openai import OpenAIModel

from src.storage.database import (
    initialize_database,
    start_cycle,
    finish_cycle,
    record_event,
)

from src.agent.event_logger import EventLogger

from src.market.tools import (
    get_latest_market_observation,
    get_recent_market_observations,
    get_market_state,
    create_market_hypothesis,
    list_pending_market_hypotheses,
    get_market_hypothesis_by_id,
    evaluate_due_market_hypotheses,
    get_market_hypothesis_history,
)

from src.learning.experience import (
    get_experience_snapshot,
    build_experience_context,
)

from src.learning.adaptation import (
    recommend_adjustment,
)
from src.storage.hypotheses import evaluate_pending_market_hypotheses

from src.market.alpaca_client import create_client
from src.market.ingestion import (
    get_ingestion_interval_seconds,
    ingest_market_data,
)
from src.decision.paper_execution import (
    PaperExecutionService,
    execution_enabled,
)
from src.decision.risk import validate_decision_risk
from src.decision.tools import (
    propose_trade_decision,
    reset_decision_cycle_context,
    set_decision_cycle_context,
)
from src.storage.decisions import (
    get_decision,
    get_decisions_for_cycle,
    transition_decision,
)


load_dotenv()


def create_model():
    return OpenAIModel(
        client_args={
            "api_key": os.environ["OPENAI_API_KEY"]
        },
        model_id="gpt-5.4-mini",
    )


def retrieve_learning_context(symbol="BTC/USD"):
    """
    Retrieve persistent forecasting experience and calculate
    a bounded adaptation recommendation.

    This function is read-only. It does not modify historical
    predictions or automatically apply adaptations.
    """

    try:
        snapshot = get_experience_snapshot(
            symbol=symbol,
            history_limit=200,
            pending_limit=100,
        )

        experience = build_experience_context(
            snapshot,
            recent_limit=10,
        )

        adaptation = recommend_adjustment(
            symbol=symbol,
            history_limit=500,
            min_samples=30,
            max_abs_offset=0.10,
            smoothing=0.25,
        )

        return {
            "status": "success",
            "experience": experience,
            "adaptation": adaptation,
        }

    except Exception as error:
        return {
            "status": "unavailable",
            "error": str(error),
            "experience": None,
            "adaptation": None,
        }


def _process_decision_proposals(
    cycle_id: int,
    *,
    paper_service: PaperExecutionService | None,
    pre_reasoning_snapshot: dict | None,
) -> None:
    proposals = get_decisions_for_cycle(cycle_id, statuses=("proposed",))
    if not proposals:
        return

    should_execute = execution_enabled()
    pre_execution_snapshot = None
    if (
        should_execute
        and paper_service is not None
        and any(item["decision_type"] in {"BUY", "SELL"} for item in proposals)
    ):
        pre_execution_snapshot = paper_service.capture_portfolio(
            cycle_id,
            capture_phase="pre_execution",
        )

    for proposal in proposals:
        if proposal["decision_type"] == "REJECT":
            saved = transition_decision(
                proposal["id"],
                "rejected",
                rejection_reason=proposal["rationale"],
                execution_status="not_required",
            )
            record_event(cycle_id, "decision_rejected_by_agent", saved)
            continue

        portfolio_snapshot = (
            pre_execution_snapshot
            if should_execute and pre_execution_snapshot is not None
            else pre_reasoning_snapshot
        )
        decision = {**proposal, "symbol": proposal["symbol"]}
        risk = validate_decision_risk(decision, portfolio_snapshot)
        if proposal["decision_type"] == "HOLD":
            saved = transition_decision(
                proposal["id"],
                "approved",
                risk_validation=risk.model_dump(mode="json"),
                execution_status="not_required",
                risk_snapshot_id=portfolio_snapshot.get("id")
                if portfolio_snapshot
                else None,
            )
            record_event(cycle_id, "decision_hold_recorded", saved)
            continue

        if not risk.approved:
            saved = transition_decision(
                proposal["id"],
                "rejected",
                risk_validation=risk.model_dump(mode="json"),
                rejection_reason="; ".join(risk.reasons),
                execution_status="risk_rejected",
                risk_snapshot_id=portfolio_snapshot.get("id")
                if portfolio_snapshot
                else None,
            )
            record_event(cycle_id, "decision_risk_rejected", saved)
            continue

        saved = transition_decision(
            proposal["id"],
            "approved",
            risk_validation=risk.model_dump(mode="json"),
            execution_status=(
                "approved_for_paper_submission"
                if should_execute
                else "approved_not_submitted"
            ),
            risk_snapshot_id=portfolio_snapshot.get("id")
            if portfolio_snapshot
            else None,
        )
        record_event(cycle_id, "decision_risk_approved", saved)

        if should_execute:
            if paper_service is None:
                raise RuntimeError(
                    "Paper execution is enabled but no paper service is configured"
                )
            persisted_decision = get_decision(proposal["id"])
            if persisted_decision is None:
                raise RuntimeError("Persisted decision disappeared before execution")
            try:
                order = paper_service.submit_approved_decision(persisted_decision)
            except Exception as error:
                record_event(
                    cycle_id,
                    "paper_order_submission_error",
                    {
                        "decision_id": proposal["id"],
                        "error_type": type(error).__name__,
                        "message": str(error),
                    },
                )
                logging.exception(
                    "Paper order submission/reconciliation failed for decision %s.",
                    proposal["id"],
                )
            else:
                record_event(cycle_id, "paper_order_reconciled", order)


def run_agent_cycle(
    paper_service: PaperExecutionService | None = None,
):
    cycle_id = start_cycle()

    try:
        pre_reasoning_snapshot = None
        if paper_service is not None:
            paper_service.reconcile_open_orders()
            pre_reasoning_snapshot = paper_service.capture_portfolio(
                cycle_id,
                capture_phase="pre_reasoning",
            )

        # Evaluate due forecasts before loading this cycle's experience.
        evaluate_pending_market_hypotheses("BTC/USD", limit=None)
        learning_context = retrieve_learning_context("BTC/USD")

        learning_context_json = json.dumps(
            learning_context,
            indent=2,
            default=str,
        )

        print("\n=== PERSISTENT LEARNING CONTEXT ===")
        print(learning_context_json)

        model = create_model()
        logger = EventLogger(cycle_id)

        agent = Agent(
            model=model,

            tools=[
                get_latest_market_observation,
                get_recent_market_observations,
                get_market_state,
                create_market_hypothesis,
                list_pending_market_hypotheses,
                get_market_hypothesis_by_id,
                evaluate_due_market_hypotheses,
                get_market_hypothesis_history,
                propose_trade_decision,
            ],

            hooks=[logger],

            system_prompt="""
You are the reasoning engine for TradeAgent.

Your responsibilities are:

1. Interpret retrieved market information.
2. Identify uncertainty.
3. Explain your reasoning.
4. Never claim to have executed a trade.
5. Never invent market observations.
6. Clearly separate observed data from predictions.
7. Use historical forecasting experience when available.

MARKET DATA

You have access to market-data tools.

Use them when market information is needed.
Base market analysis on retrieved observations.
Clearly identify missing or outdated information.

PERSISTENT EXPERIENCE

You receive a persistent learning context containing:

- Previously evaluated hypotheses.
- Previous predicted returns.
- Actual realized returns.
- Directional prediction accuracy.
- Prediction errors.
- Confidence calibration.
- Historical performance metrics.
- Bounded adaptation recommendations.

Use this information when forming new hypotheses.

Specifically:

1. Examine previous predictions and their outcomes.
2. Identify patterns in forecasting errors.
3. Consider whether previous confidence estimates
   were consistent with observed accuracy.
4. Distinguish historical evidence from current
   market observations.
5. Do not treat a small sample as statistically
   conclusive.
6. Do not invent experiences or historical outcomes.
7. Never modify or rewrite historical records.
8. Do not claim that learning occurred merely
   because historical information was retrieved.

ADAPTATION

An adaptation recommendation is a bounded proposal,
not an automatic instruction.

- Consider the recommendation when assigning confidence.
- Do not exceed the recommendation's stated bounds.
- Do not treat confidence adjustments as changes to
  predicted market returns.
- Do not alter trading behavior or execute trades.
- If there is insufficient historical data, acknowledge
  that adaptation is unavailable.
- Never fabricate a confidence adjustment.

HYPOTHESIS GENERATION

When making a prediction:

1. Retrieve the current structured market state first.
2. Review pending hypotheses.
3. Review historical hypothesis outcomes.
4. Use due-forecast outcomes already included in persistent experience.
5. Unless an equivalent pending prediction exists,
   create at least one measurable hypothesis.
6. Mixed evidence should lower confidence or lead to
   a neutral forecast, not automatic abstention.
7. Every forecast must specify:
   - Bullish, bearish, or neutral direction.
   - Decimal expected return.
   - Confidence between 0 and 1.
   - Positive evaluation horizon in candles.
   - Supporting market observations.
   - Observable invalidation conditions.
8. Ground predictions in retrieved market data.
9. Save predictions using create_market_hypothesis.
10. Do not create duplicate pending hypotheses.
11. If market data is missing or insufficient,
    do not manufacture a prediction.

EXPERIMENTAL INTEGRITY

Hypothesis generation is experimental forecasting,
not trade authorization.

Historical outcomes should inform future reasoning,
but they must not be confused with current observations.

Do not change historical predictions to make
performance appear better.

Do not claim improved forecasting performance
without sufficient evaluated evidence.

You are currently operating in development mode.
No real trading is permitted.

DECISION PROPOSALS

You may optionally record a decision proposal for this cycle
when the evidence and portfolio context support it. This is
separate from experimental forecasting.

- Use propose_trade_decision to persist a BUY, SELL, HOLD,
  or REJECT proposal grounded in retrieved market state.
- BUY and SELL must cite a relevant saved hypothesis, specify
  a bounded quantity, and explain the rationale.
- HOLD and REJECT must not include order fields.
- A proposal is not an order and does not authorize trading.
- Deterministic risk checks run after your response.
- Never claim that an order was submitted or filled.
""",
        )

        context_token = set_decision_cycle_context(
            cycle_id=cycle_id,
            portfolio_snapshot=pre_reasoning_snapshot,
        )
        try:
            response = agent(f"""
Analyze the current BTC/USD market state.

PERSISTENT LEARNING CONTEXT

The following information was retrieved from TradeAgent's
historical experience database before this reasoning cycle.

Use it as historical evidence, not as current market data.

{learning_context_json}

ANALYSIS TASK

1. Retrieve the structured market state using get_market_state.

2. Explain the trend across available measurements.

3. Compare short-term and longer-term momentum.

4. Assess volatility and relative volume.

5. Distinguish numerical observations from interpretations.

6. Identify uncertainty and limitations in the available data.

7. Review pending hypotheses.

8. Use the evaluated outcomes included in this cycle's persistent experience.

9. Review evaluated outcomes in the persistent experience
   context and identify relevant patterns in prior errors.

10. Consider the bounded adaptation recommendation when
    assigning confidence. Do not automatically modify
    the recommendation or apply it as a trading rule.

11. Unless an equivalent pending prediction exists,
    create at least one measurable hypothesis for the
    current market state.

12. Include the direction, expected return, confidence,
    horizon, supporting evidence, and invalidation conditions.

13. Treat this as experimental forecasting only,
    not trade authorization.

Do not invent market measurements, historical experiences,
or evaluation results.

If market state is unavailable or incomplete,
do not manufacture a prediction.

Due forecasts were evaluated before the persistent learning
context was retrieved, so newly available outcomes are
included in your reasoning for this cycle.

If a decision is appropriate, use propose_trade_decision
to record a proposal only. Do not treat it as an order.
""")
        finally:
            reset_decision_cycle_context(context_token)

        _process_decision_proposals(
            cycle_id,
            paper_service=paper_service,
            pre_reasoning_snapshot=pre_reasoning_snapshot,
        )

        finish_cycle(cycle_id, "completed")

        return response

    except KeyboardInterrupt:
        finish_cycle(cycle_id, "failed")
        raise
    except Exception:
        finish_cycle(cycle_id, "failed")
        raise


def run_agent(max_cycles: int | None = None) -> None:
    """Ingest market data before each reasoning cycle until shutdown."""
    if max_cycles is not None and (
        not isinstance(max_cycles, int)
        or isinstance(max_cycles, bool)
        or max_cycles <= 0
    ):
        raise ValueError("max_cycles must be a positive integer or None")

    initialize_database()
    interval_seconds = get_ingestion_interval_seconds()
    client = create_client()
    should_execute = execution_enabled()
    has_paper_credentials = bool(
        os.getenv("ALPACA_PAPER_API_KEY")
        or os.getenv("ALPACA_PAPER_SECRET_KEY")
    )
    paper_service = None
    if should_execute or has_paper_credentials:
        paper_service = PaperExecutionService()

    # Startup backfill is required to succeed before the first reasoning cycle.
    ingest_market_data(client)

    cycles_started = 0
    try:
        while max_cycles is None or cycles_started < max_cycles:
            try:
                run_agent_cycle(paper_service=paper_service)
            except Exception:
                logging.exception("Agent reasoning cycle failed.")
            cycles_started += 1

            if max_cycles is not None and cycles_started >= max_cycles:
                break

            while True:
                time.sleep(interval_seconds)
                try:
                    ingest_market_data(client)
                    break
                except Exception:
                    logging.exception(
                        "Market ingestion failed; retrying before the next "
                        "reasoning cycle."
                    )
    except KeyboardInterrupt:
        logging.info("TradeAgent shutting down.")


if __name__ == "__main__":
    run_agent()
