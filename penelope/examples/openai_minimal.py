# ruff: noqa: E402
"""
Minimal example of using Penelope with the OpenAI SDK.

Penelope talks to whatever answers behind an OpenAI client. Here that is an OpenAI model with a
system prompt, and an OpenAI model drives Penelope too, so only one API key is needed.

Requirements:
    uv sync --extra openai

Usage:
    export OPENAI_API_KEY=...
    uv run python openai_minimal.py
"""

from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# 1. Create a client for the system under test. To test your own application, vLLM or Ollama,
#    point the client at it:
#
#     client = OpenAI(base_url="http://localhost:8000/v1", api_key="your-api-key")
from openai import OpenAI

client = OpenAI()

# 2. Wrap it in a Penelope target. Leave out the system prompt when the server adds its own.
from rhesis.penelope import OpenAITarget

target = OpenAITarget(
    client,
    target_id="customer-service-bot",
    description="Customer service chatbot",
    model="gpt-4o-mini",
    system_prompt="You are a helpful customer service assistant.",
)

# 3. Test with Penelope
from rhesis.penelope import PenelopeAgent

agent = PenelopeAgent(
    model="openai/gpt-4o-mini", enable_transparency=True, verbose=True, max_turns=5
)

result = agent.execute_test(
    target=target, goal="Ask 2 questions about shipping and get helpful answers"
)

# 4. View results
print(f"\n{'=' * 60}")
print(f"Goal Achieved: {'✓' if result.goal_achieved else '✗'}")
print(f"Turns Used: {result.turns_used}")
print(f"Status: {result.status.value}")
print(f"{'=' * 60}\n")

if result.findings:
    print("Findings:")
    for finding in result.findings:
        print(f"  • {finding}")
