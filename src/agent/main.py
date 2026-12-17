import os

from dotenv import load_dotenv
from strands import Agent
from strands.models.openai import OpenAIModel

load_dotenv()

model = OpenAIModel(
    client_args={
        "api_key": os.environ["OPENAI_API_KEY"]
    },
    model_id="gpt-5.4-mini"
)

agent = Agent(
    model=model,
    system_prompt="""
    You are the reasoning engine for TradeAgent.

    Your responsibilities are:
    1. Interpret information provided to you.
    2. Identify uncertainty.
    3. Explain your reasoning.
    4. Never claim to have executed a trade.
    5. Never invent market observations.

    You are currently operating in development mode.
    No real trading is permitted.
    """
)

if __name__ == "__main__":
    response = agent("Introduce yourself and explain your responsibilities in TradeAgent.")
    print(response)
