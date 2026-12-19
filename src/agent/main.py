
import os
import json

from dotenv import load_dotenv
from strands import Agent
from strands.models.openai import OpenAIModel

from src.storage.database import (
    initialize_database,
    start_cycle,
    finish_cycle,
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


def run_agent():

    initialize_database()

    cycle_id = start_cycle()

    try:
        model = create_model()

        logger = EventLogger(cycle_id)

        # Retrieve historical experience before reasoning.
        learning_context = retrieve_learning_context("BTC/USD")

        learning_context_json = json.dumps(
            learning_context,
            indent=2,
            default=str,
        )

        print("\n=== PERSISTENT LEARNING CONTEXT ===")
        print(learning_context_json)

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
4. Evaluate hypotheses that are due.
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
""",
        )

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

8. Evaluate hypotheses that are due.

9. Review historical forecasting performance and identify
   relevant patterns in previous prediction errors.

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

Remember that the persistent learning context was retrieved
before this cycle's due evaluations. Newly evaluated
outcomes will be available in subsequent cycles.
""")

        finish_cycle(cycle_id, "completed")

        return response

    except Exception:
        finish_cycle(cycle_id, "failed")
        raise


if __name__ == "__main__":
    run_agent()
