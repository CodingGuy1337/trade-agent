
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
    get_recent_market_observations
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
                get_recent_market_observations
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

            You have access to market-data tools.
            Use them when market information is needed.
            Base market analysis on retrieved observations.
            Clearly identify missing or outdated information.

            You are currently operating in development mode.
            No real trading is permitted.
            """
        )

        response = agent(
            "Retrieve the latest BTC/USD observation using your market-data tools. "
            "Report the bid, ask, midpoint, spread, and observation timestamp. "
            "Then briefly interpret the quote."
        )

        print(response)

        finish_cycle(cycle_id, "completed")

    except Exception:
        finish_cycle(cycle_id, "failed")
        raise


if __name__ == "__main__":
    run_agent()
