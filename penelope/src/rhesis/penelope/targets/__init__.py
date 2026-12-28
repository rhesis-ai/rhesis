"""
Target abstractions for Penelope.

Targets represent what Penelope tests. Currently supports:
- EndpointTarget: Rhesis endpoints (via SDK)
- LangChainTarget: LangChain chains, agents, and runnables
- LangGraphTarget: LangGraph compiled graphs and agents
- MAFTarget: MAF (Microsoft Agent Framework) agents
- PydanticAITarget: Pydantic AI agents
- GoogleADKTarget: Google ADK runners and agents
- HaystackTarget: Haystack pipelines and agents
- OpenAITarget: OpenAI clients, including ones for OpenAI-compatible endpoints

Future targets may include:
- AgentTarget: Other AI agents
- SystemTarget: Complete systems
- Custom targets: User-defined
"""

from rhesis.penelope.targets.endpoint import EndpointTarget
from rhesis.penelope.targets.google_adk import GoogleADKTarget
from rhesis.penelope.targets.haystack import HaystackTarget
from rhesis.penelope.targets.langchain import LangChainTarget
from rhesis.penelope.targets.langgraph import LangGraphTarget
from rhesis.penelope.targets.maf import MAFTarget
from rhesis.penelope.targets.openai import OpenAITarget
from rhesis.penelope.targets.pydantic_ai import PydanticAITarget
from rhesis.sdk.targets import Target, TargetResponse

__all__ = [
    "Target",
    "TargetResponse",
    "EndpointTarget",
    "LangChainTarget",
    "LangGraphTarget",
    "MAFTarget",
    "PydanticAITarget",
    "GoogleADKTarget",
    "HaystackTarget",
    "OpenAITarget",
]

# Deprecated alias: MicrosoftAgentFrameworkTarget was renamed to MAFTarget.
_DEPRECATED_ALIASES = {"MicrosoftAgentFrameworkTarget": MAFTarget}


def __getattr__(name: str):
    if name in _DEPRECATED_ALIASES:
        import warnings

        warnings.warn(
            f"{name} is deprecated; use MAFTarget instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return _DEPRECATED_ALIASES[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
