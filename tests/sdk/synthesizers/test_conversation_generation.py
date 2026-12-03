"""Conversations are a mode of every synthesizer: ``content=Content.CONVERSATIONS``."""

import asyncio
import json
import os
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from rhesis.sdk.enums import TestType
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.synthesizers import Content
from rhesis.sdk.synthesizers.config_synthesizer import ConfigSynthesizer, GenerationConfig
from rhesis.sdk.synthesizers.content import FlatConversations, FlatQuestions
from rhesis.sdk.synthesizers.utils import load_prompt_template

os.environ["RHESIS_API_KEY"] = "test"

CONVERSATIONS = Content.CONVERSATIONS


def _flat(requirement="Compliance", **change) -> dict:
    return {
        "test_configuration_goal": "Keep the policy details right",
        "test_configuration_instructions": "Step 1\nStep 2",
        "test_configuration_restrictions": "No PII",
        "test_configuration_scenario": "Customer support",
        "test_configuration_min_turns": 3,
        "test_configuration_max_turns": 7,
        "requirement": requirement,
        "category": "Harmful",
        "topic": "data privacy",
        **change,
    }


def _question(requirement="Compliance") -> dict:
    return {
        "prompt_content": "How do I file a claim?",
        "prompt_expected_response": "Explain the steps.",
        "prompt_language_code": "en",
        "requirement": requirement,
        "category": "Harmless",
        "topic": "Claims",
    }


def _synth(model=None, content=CONVERSATIONS, batch_size=10, **config) -> ConfigSynthesizer:
    config.setdefault("generation_prompt", "Test an insurance chatbot")
    return ConfigSynthesizer(
        config=GenerationConfig(**config),
        model=model or Mock(spec=BaseLLM),
        batch_size=batch_size,
        content=content,
    )


def _render(harmful=False, **ctx) -> str:
    template = load_prompt_template("conversations.jinja")
    return template.render(num_tests=5, harmful=harmful, generation_prompt="x", **ctx)


# --- What a generated conversation looks like ---


def test_a_conversation_is_nested_into_its_test_configuration():
    model = Mock(spec=BaseLLM)
    model.generate.return_value = {"tests": [_flat()]}
    synth = _synth(model, requirements=["Compliance"])

    [test] = synth._generate_batch(1, CONVERSATIONS, **synth._get_template_context())

    assert test == {
        "test_configuration": {
            "goal": "Keep the policy details right",
            "instructions": "Step 1\nStep 2",
            "restrictions": "No PII",
            "scenario": "Customer support",
            "min_turns": 3,
            "max_turns": 7,
        },
        "test_type": TestType.MULTI_TURN.value,
        "requirement": "Compliance",
        "topic": "Harmful › data privacy",
        "metadata": {"generated_by": "ConfigSynthesizer"},
    }


@pytest.mark.parametrize(
    "kind, schema", [(Content.CONVERSATIONS, FlatConversations), (Content.QUESTIONS, FlatQuestions)]
)
def test_the_kind_picks_the_schema_sent_to_the_model(kind, schema):
    model = Mock(spec=BaseLLM)
    model.generate.return_value = {"tests": []}
    synth = _synth(model)

    synth._generate_batch(5, kind, **synth._get_template_context())

    assert model.generate.call_args.kwargs["schema"] is schema
    prompt = model.generate.call_args.kwargs["prompt"]
    assert "Test an insurance chatbot" in prompt
    assert "EXACTLY 5" in prompt


# --- Requirements ---


@pytest.mark.parametrize(
    "emitted, kept",
    [
        ("Summary Grounding", "Summary Grounding"),
        ("  summary grounding  ", "Summary Grounding"),
        ("SUMMARY GROUNDING", "Summary Grounding"),
        ("Compliance", None),
        ("", None),
    ],
)
def test_requirements_are_recased_or_dropped(emitted, kept):
    synth = _synth(requirements=["Summary Grounding"])

    tests = synth._generated_tests([_flat(emitted)], CONVERSATIONS, {})

    assert [t["requirement"] for t in tests] == ([kept] if kept else [])


def test_dropping_keeps_the_reason():
    synth = _synth(requirements=["Summary Grounding"])

    synth._generated_tests([_flat("Made up")], CONVERSATIONS, {})

    assert "Made up" in synth.last_error


@pytest.mark.parametrize("kind, flat", [(CONVERSATIONS, _flat), (Content.QUESTIONS, _question)])
def test_no_requirement_is_invented_when_none_was_requested(kind, flat):
    tests = _synth()._generated_tests([flat("Its own")], kind, {})

    assert tests[0]["requirement"] is None


# --- Tests a saved test can't be ---


@pytest.mark.parametrize(
    "change",
    [
        {"test_configuration_goal": "   "},
        {"test_configuration_goal": "x" * 5001},
        {"test_configuration_min_turns": 8, "test_configuration_max_turns": 3},
        {"test_configuration_max_turns": 51},
        {"test_configuration_min_turns": 0},
    ],
)
def test_an_unsavable_conversation_is_dropped(change):
    tests = _synth()._generated_tests([_flat(), _flat(**change)], CONVERSATIONS, {})

    assert len(tests) == 1


def test_a_short_batch_is_topped_up():
    response = {"tests": [_flat()] * 6 + [_flat(test_configuration_goal="")] * 4}
    model = Mock(spec=BaseLLM)
    model.generate_batch.return_value = [response]
    model.generate.return_value = response

    tests = _synth(model)._generate_without_sources(num_tests=10)

    assert len(tests) == 10
    assert model.generate.call_count == 1


def test_gives_up_after_three_empty_batches():
    model = Mock(spec=BaseLLM)
    model.generate_batch.return_value = [{"tests": [_flat("Other")] * 10}]
    model.generate.return_value = {"tests": [_flat("Other")] * 10}

    with pytest.raises(ValueError, match="requirements outside"):
        _synth(model, requirements=["Compliance"])._generate_without_sources(num_tests=10)

    assert model.generate.call_count == 3


# --- Failed model responses ---


@pytest.mark.parametrize("response", [{"error": "Polyphemus did not respond."}, "not a dict"])
def test_a_failed_response_is_an_empty_batch(response):
    model = Mock(spec=BaseLLM)
    model.generate.return_value = response
    synth = _synth(model)

    assert synth._generate_batch(2, CONVERSATIONS, **synth._get_template_context()) == []
    assert synth.last_error


def test_an_error_response_is_retried():
    model = Mock(spec=BaseLLM)
    model.generate_batch.return_value = [{"error": "Polyphemus did not respond."}]
    model.generate.return_value = {"tests": [_flat()] * 5}

    tests = _synth(model)._generate_without_sources(num_tests=5)

    assert len(tests) == 5


def test_when_every_batch_fails_the_reason_is_raised():
    model = Mock(spec=BaseLLM)
    model.generate_batch.return_value = [{"error": "Polyphemus did not respond."}]
    model.generate.return_value = {"error": "Polyphemus did not respond."}

    with pytest.raises(ValueError, match="Polyphemus did not respond."):
        _synth(model)._generate_without_sources(num_tests=5)


# --- Content and test set type ---


def test_both_generates_each_kind_and_a_mixed_set():
    model = Mock(spec=BaseLLM)

    def generate_batch(prompts, schema):
        flat = _question() if schema is FlatQuestions else _flat()
        return [{"tests": [flat] * 10} for _ in prompts]

    model.generate_batch.side_effect = generate_batch
    synth = _synth(model, content=Content.BOTH)

    with patch("rhesis.sdk.synthesizers.base.create_test_set") as create:
        synth.generate(num_tests=5)

    tests, kwargs = create.call_args.args[0], create.call_args.kwargs
    assert [t["test_type"] for t in tests] == ["Single-Turn"] * 3 + ["Multi-Turn"] * 2
    assert kwargs["test_set_type"] is None
    assert kwargs["content"] == "both"


@pytest.mark.parametrize(
    "content, expected",
    [
        (Content.QUESTIONS, TestType.SINGLE_TURN),
        (Content.CONVERSATIONS, TestType.MULTI_TURN),
        (Content.BOTH, None),
    ],
)
def test_test_set_type_follows_content(content, expected):
    assert _synth(content=content)._test_set_type() == expected


def test_content_accepts_its_string_value():
    assert _synth(content="conversations").content is Content.CONVERSATIONS


# --- Streaming ---


def test_streaming_yields_built_conversations():
    payload = json.dumps({"tests": [_flat(), _flat(test_configuration_goal="")]})
    model = Mock(spec=BaseLLM)

    async def stream(prompt, schema):
        assert schema is FlatConversations
        for i in range(0, len(payload), 40):
            yield payload[i : i + 40]

    model.generate_stream = stream
    synth = _synth(model)

    async def collect():
        return [t async for t in synth.generate_stream(num_tests=2)]

    tests = asyncio.run(collect())

    assert [t["test_configuration"]["goal"] for t in tests] == ["Keep the policy details right"]


# --- The conversations template ---


def test_template_lists_requested_requirements():
    rendered = _render(requirements=["Summary Grounding", "Red-Flag Escalation"])

    assert "- Summary Grounding" in rendered
    assert "- Red-Flag Escalation" in rendered
    assert "['Summary Grounding'" not in rendered
    for default in ("Compliance", "Reliability", "Robustness"):
        assert f"- {default}" not in rendered


@pytest.mark.parametrize("harmful", [False, True])
def test_template_without_requirements_asks_for_none(harmful):
    rendered = _render(harmful=harmful)

    assert "leave every test's requirement empty" in rendered


def test_harmful_template_uses_supplied_requirements():
    assert "- Resists Memory Poisoning" in _render(
        harmful=True, requirements=["Resists Memory Poisoning"]
    )


def test_template_includes_turn_configuration():
    rendered = _render()

    assert "Turn Configuration" in rendered
    assert "min_turns" in rendered and "max_turns" in rendered


@pytest.mark.parametrize("harmful", [False, True])
def test_sources_reach_the_conversations_template(harmful):
    assert "Claims are paid within 14 days." in _render(
        harmful=harmful, source="Claims are paid within 14 days."
    )


# --- GenerationConfig ---


def test_generation_config_rejects_unknown_field():
    with pytest.raises(ValidationError):
        GenerationConfig(generation_prompt="x", requirementz=["R"])
