"""Regression test: rhesis.penelope.targets must import without optional deps.

langchain, langgraph, pydantic-ai, google-adk, haystack-ai, openai, and the
agent-framework packages are all optional dependencies of rhesis-penelope (see
penelope/pyproject.toml). LangChainTarget, LangGraphTarget, PydanticAITarget,
MAFTarget, GoogleADKTarget, HaystackTarget, and OpenAITarget are imported
unconditionally from targets/__init__.py, so none of their modules may import those
optional packages at module level - only inside the functions that actually need them.
"""

import builtins
import sys

import pytest

# Blocked module paths. Dotted entries block that module and its submodules only:
# ``google`` is a namespace package shared with unrelated distributions, so
# blocking it wholesale would take out imports that have nothing to do with ADK.
_BLOCKED = {
    "langchain_core",
    "langgraph",
    "pydantic_ai",
    "agent_framework",
    "google.adk",
    "google.genai",
    "haystack",
    "openai",
}


def _is_blocked(module_name: str) -> bool:
    return any(
        module_name == blocked or module_name.startswith(f"{blocked}.") for blocked in _BLOCKED
    )


@pytest.fixture
def block_optional_deps(monkeypatch):
    """Make imports of every optional framework raise ImportError,
    and drop any already-imported rhesis.penelope modules so the next import
    is forced to go through the (now-blocked) optional packages fresh.
    """
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if _is_blocked(name):
            raise ImportError(f"simulated: {name} not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    removed = {}
    for mod_name in list(sys.modules):
        if _is_blocked(mod_name) or mod_name.startswith("rhesis.penelope"):
            removed[mod_name] = sys.modules.pop(mod_name)

    yield

    sys.modules.update(removed)


def test_targets_package_imports_without_optional_deps(block_optional_deps):
    import rhesis.penelope.targets as targets

    assert targets.EndpointTarget is not None
    assert targets.LangChainTarget is not None
    assert targets.LangGraphTarget is not None
    assert targets.PydanticAITarget is not None
    assert targets.MAFTarget is not None
    assert targets.GoogleADKTarget is not None
    assert targets.HaystackTarget is not None
    assert targets.OpenAITarget is not None


def test_endpoint_target_usable_without_optional_deps(block_optional_deps):
    from unittest.mock import Mock

    from rhesis.penelope.targets import EndpointTarget

    endpoint = Mock()
    endpoint.id = "endpoint-123"
    endpoint.fields = {"name": "Test", "url": "https://test.com"}

    target = EndpointTarget(endpoint=endpoint)
    assert target.target_id == "endpoint-123"


def test_google_adk_target_constructible_without_adk_installed(block_optional_deps):
    """The target duck-types the runner, so construction must not need ADK."""

    from rhesis.penelope.targets import GoogleADKTarget

    class FakeRunner:
        app_name = "fake"
        session_service = object()

        async def run_async(self, **kwargs):  # pragma: no cover - not driven here
            raise AssertionError("not driven in this test")

    target = GoogleADKTarget(FakeRunner(), "adk-bot")
    assert target.target_id == "adk-bot"
    assert target.target_type == "google_adk"


def test_openai_target_usable_without_openai_installed(block_optional_deps):
    """The target only calls the client it is given, so it must not need the package."""
    from unittest.mock import MagicMock

    from rhesis.penelope.targets import OpenAITarget

    client = MagicMock()
    client.chat.completions.create.return_value.choices[0].message.content = "Hello there"

    target = OpenAITarget(client, "support-bot", model="gpt-4o-mini")
    assert target.send_message("Hi").content == "Hello there"
