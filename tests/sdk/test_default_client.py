"""@endpoint, @probe and @metric make a client from the environment when the code made none."""

import asyncio
import importlib
from unittest.mock import MagicMock

import pytest

from rhesis.sdk.decorators import _state, endpoint, metric, observe, probe
from rhesis.sdk.telemetry import auto_instrument


@pytest.fixture
def rhesis_module():
    # Looked up per test: other tests reload this module, which replaces RhesisClient.
    return importlib.import_module("rhesis.sdk.clients.rhesis")


@pytest.fixture
def no_client(monkeypatch, rhesis_module):
    """No default client, a client that registers locally, and a recorder of registrations."""
    RhesisClient = rhesis_module.RhesisClient
    monkeypatch.setattr(_state, "_default_client", None)
    monkeypatch.setattr(rhesis_module, "CONNECTOR_DISABLED", False)
    monkeypatch.setenv("RHESIS_PROJECT_ID", "p-1")
    monkeypatch.setattr(RhesisClient, "_init_telemetry", lambda self: None)
    monkeypatch.setattr(
        RhesisClient, "_init_tracer", lambda self: setattr(self, "_tracer", MagicMock())
    )
    registered = []
    for kind in ("endpoint", "probe", "metric"):
        monkeypatch.setattr(
            RhesisClient,
            f"register_{kind}",
            lambda self, name, func, meta, kind=kind: registered.append((self, kind, name)),
        )
    return registered


def test_endpoint_makes_one_client_from_the_environment(no_client, monkeypatch, rhesis_module):
    monkeypatch.setenv("RHESIS_API_KEY", "rh-key")
    monkeypatch.setenv("RHESIS_BASE_URL", "http://rhesis.test")

    @endpoint()
    def ask(question: str) -> str:
        return question

    @endpoint()
    def ask_again(question: str) -> str:
        return question

    client = _state.get_default_client()
    assert isinstance(client, rhesis_module.RhesisClient)
    assert (client.api_key, client._base_url) == ("rh-key", "http://rhesis.test")
    assert no_client == [(client, "endpoint", "ask"), (client, "endpoint", "ask_again")]


def test_probe_and_metric_make_the_client_too(no_client, monkeypatch):
    monkeypatch.setenv("RHESIS_API_KEY", "rh-key")

    @probe()
    def refunds() -> dict:
        return {}

    @metric(score_type="binary")
    def always(output: str) -> dict:
        return {"score": 1.0}

    assert [(kind, name) for _, kind, name in no_client] == [
        ("probe", "refunds"),
        ("metric", "always"),
    ]


def test_without_a_key_the_decorators_leave_the_agent_as_it_is(no_client, monkeypatch, caplog):
    monkeypatch.delenv("RHESIS_API_KEY", raising=False)
    monkeypatch.setattr(_state, "_no_key_said", False)

    def ask(question: str) -> str:
        return question

    @observe()
    def look_up(key: str) -> str:
        return key

    @observe()
    def tokens():
        yield "a"

    @observe()
    async def think() -> str:
        return "done"

    assert endpoint()(ask) is ask
    assert probe()(ask) is ask and metric(score_type="binary")(ask) is ask
    assert (look_up("k"), list(tokens()), asyncio.run(think())) == ("k", ["a"], "done")
    assert no_client == [] and _state.get_default_client() is None
    [said] = [r.getMessage() for r in caplog.records if "RHESIS_API_KEY" in r.getMessage()]
    assert "rhesis run module:function" in said


def test_observe_with_a_key_still_asks_for_a_client(no_client, monkeypatch):
    monkeypatch.setenv("RHESIS_API_KEY", "rh-key")

    @observe()
    def look_up() -> None: ...

    with pytest.raises(RuntimeError, match="not initialized"):
        look_up()


def test_a_disabled_connector_leaves_the_function_alone(no_client, monkeypatch, rhesis_module):
    monkeypatch.delenv("RHESIS_API_KEY", raising=False)
    monkeypatch.setattr(rhesis_module, "CONNECTOR_DISABLED", True)

    def ask(question: str) -> str:
        return question

    assert endpoint()(ask) is ask
    assert no_client == []


def test_a_client_the_code_made_is_used_as_is(no_client, monkeypatch, rhesis_module):
    explicit = MagicMock(is_disabled=False)
    _state._register_default_client(explicit)
    made = MagicMock()
    monkeypatch.setattr(rhesis_module.RhesisClient, "from_environment", made)

    @endpoint()
    def ask(question: str) -> str:
        return question

    made.assert_not_called()
    assert explicit.register_endpoint.call_args.args[0] == "ask"
    assert _state.get_default_client() is explicit


def test_decorators_work_without_parentheses(no_client, monkeypatch):
    monkeypatch.setenv("RHESIS_API_KEY", "rh-key")

    @endpoint
    def ask(question: str) -> str:
        return question

    @probe
    def refunds() -> dict:
        return {"n": 1}

    @metric
    def always(output: str) -> dict:
        return {"score": 1.0}

    assert [(kind, name) for _, kind, name in no_client] == [
        ("endpoint", "ask"),
        ("probe", "refunds"),
        ("metric", "always"),
    ]
    assert refunds() == {"n": 1}


def test_auto_instrument_makes_the_client_or_does_nothing(no_client, monkeypatch, caplog):
    integration = MagicMock(framework_name="fake")
    monkeypatch.setattr(
        "rhesis.sdk.telemetry.integrations.get_all_integrations", lambda: {"fake": integration}
    )
    monkeypatch.setattr("rhesis.sdk.telemetry.observer._instrumented_frameworks", [])
    monkeypatch.setattr(_state, "_no_key_said", False)
    monkeypatch.delenv("RHESIS_API_KEY", raising=False)

    assert auto_instrument() == [] and not integration.enable.called
    assert "so auto_instrument() and the Rhesis decorators do nothing" in caplog.text

    monkeypatch.setenv("RHESIS_API_KEY", "rh-key")
    integration.enable.side_effect = lambda: _state.get_default_client() is not None
    assert auto_instrument() == ["fake"]
