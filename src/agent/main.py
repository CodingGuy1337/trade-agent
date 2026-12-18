
import os

from dotenv import load_dotenv
from strands import Agent
from strands.models.openai import OpenAIModel

from src.storage.database import (
    initialize_database,
    start_cycle,
    finish_cycle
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


load_dotenv()


def create_model():
    return OpenAIModel(
        client_args={
            "api_key": os.environ["OPENAI_API_KEY"]
        },
        model_id="gpt-5.4-mini"
    )


def run_agent():

    initialize_database()

    cycle_id = start_cycle()

    try:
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
            ],
            hooks=[logger],
            system_prompt="""
            You are the reasoning engine for TradeAgent.

            Your responsibilities are:
            1. Interpret information provided to you.
            2. Identify uncertainty.
            3. Explain your reasoning.
            4. Never claim to have executed a trade.
            5. Never invent market observations.
            6. Clearly separate observed data from predictions.

            You have access to market-data tools.
            Use them when market information is needed.
            Base market analysis on retrieved observations.
            Clearly identify missing or outdated information.

            When making a prediction:
            - Retrieve the current structured market state first.
            - Review pending hypotheses and evaluated history, and evaluate
              due hypotheses before using prior outcomes.
            - Only propose a hypothesis when evidence supports a specific,
              useful prediction that is not redundant with an existing one.
            - State a measurable direction, expected return as a decimal
              (0.02 means 2%), confidence from 0 to 1, and horizon in candles.
            - Explain the supporting evidence and specify invalidation
              conditions.
            - Save it with create_market_hypothesis so the reference state and
              reference price are captured from market data.
            - Do not create a hypothesis merely to fill a cycle.
            Do not claim that recorded outcomes cause the system to learn or
            adapt; they are retained for later evaluation and research.

            You are currently operating in development mode.
            No real trading is permitted.
            """
        )

        response = agent("""
        Analyze the current BTC/USD market state.

        1. Retrieve the structured market state using get_market_state.
        2. Explain the trend across the available measurements.
        3. Compare short-term and longer-term momentum.
        4. Assess volatility and relative volume.
        5. Distinguish numerical observations from interpretations.
        6. Identify uncertainty and limitations in the available data.
        7. Review pending and evaluated hypotheses, and evaluate any that are
           due. If the evidence supports a specific, non-redundant prediction,
           create and save it with measurable fields and invalidation
           conditions. Otherwise, do not create one.

        Do not invent market measurements or predict price movements
        without explaining the evidence supporting your hypothesis.
        """)


        finish_cycle(cycle_id, "completed")

    except Exception:
        finish_cycle(cycle_id, "failed")
        raise


if __name__ == "__main__":
    run_agent()
