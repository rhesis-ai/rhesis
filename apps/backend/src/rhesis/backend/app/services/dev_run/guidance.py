"""What a coding agent needs to connect an agent not written in Python, returned as data.

Traces go to the OTLP route; test calls reach the agent through a small Python bridge,
an ``@endpoint`` that forwards to the agent's local HTTP server.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict

BRIDGE_FILE = "rhesis_bridge.py"
BRIDGE_RUN = "uv run --python 3.12 --with rhesis-sdk python rhesis_bridge.py"
DEFAULT_AGENT_URL = "http://localhost:3000/chat"

# Stays alive serving one function. The traceparent header joins the agent's spans to the test.
BRIDGE_CODE = '''"""Lets Rhesis call the agent's local HTTP server. Run it next to the agent."""
import os

import requests
from dotenv import load_dotenv

load_dotenv(".env.rhesis")
load_dotenv()
os.environ.setdefault("RHESIS_ENVIRONMENT", "local")

from opentelemetry.propagate import inject  # noqa: E402
from rhesis.sdk import RhesisClient, endpoint  # noqa: E402

client = RhesisClient.from_environment()
AGENT_URL = os.environ.get("AGENT_URL", "{agent_url}")


@endpoint()
def chat(input: str, session_id: str | None = None) -> dict:
    headers: dict = {{}}
    inject(headers)
    body = {{"input": input, "session_id": session_id}}
    response = requests.post(AGENT_URL, json=body, headers=headers, timeout=600)
    response.raise_for_status()
    return response.json()


if __name__ == "__main__":
    client.connect()
'''


class AgentRuntime(str, Enum):
    """What the agent is written in, which decides how it connects."""

    PYTHON = "python"
    OTHER = "other"


def otlp_guidance(base_url: str, environment: str = "local") -> Dict[str, Any]:
    """The exporter settings. ``rhesis connect --otlp`` writes them, with the key, to .env."""
    return {
        "env": {
            "OTEL_EXPORTER_OTLP_ENDPOINT": f"{base_url.rstrip('/')}/telemetry",
            "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
            "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Bearer%20<RHESIS_API_KEY>",
            "OTEL_RESOURCE_ATTRIBUTES": f"deployment.environment={environment}",
        },
        "note": "rhesis connect --otlp writes these to the agent's env file with the real key.",
    }


def bridge_guidance(agent_url: str = DEFAULT_AGENT_URL) -> Dict[str, Any]:
    """The bridge file, how to run it, and what the agent's server must accept."""
    return {
        "file": BRIDGE_FILE,
        "code": BRIDGE_CODE.format(agent_url=agent_url),
        "run": BRIDGE_RUN,
        "agent_contract": (
            'POST {"input", "session_id"} as JSON, answer JSON; read the traceparent header '
            "so the agent's spans join the test's trace. Set AGENT_URL if it differs."
        ),
    }
