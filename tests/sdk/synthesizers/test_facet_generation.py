"""Every synthesizer writes scripted tests, simulated tests, or both: ``facet``."""

import asyncio
import json
import os
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.spec.models import Facet
from rhesis.sdk.synthesizers import GenerationFacet
from rhesis.sdk.synthesizers.config_synthesizer import ConfigSynthesizer, GenerationConfig
from rhesis.sdk.synthesizers.context_synthesizer import ContextSynthesizer
from rhesis.sdk.synthesizers.generation import FlatTests
from rhesis.sdk.synthesizers.utils import load_prompt_template

os.environ["RHESIS_API_KEY"] = "test"

SCRIPTED, SIMULATED = Facet.SCRIPTED, Facet.SIMULATED


def _simulated(requirement="Compliance", **change) -> dict:
    return {
        "turns": [],
        "goal": "Keep the policy details right",
        "instructions": "Step 1\nStep 2",
        "restrictions": "No PII",
        "scenario": "Customer support",
        "min_turns": 3,
        "max_turns": 7,
        "language_code": "de",
        "requirement": requirement,
        "category": "Harmful",
        "topic": "data privacy",
        **change,
    }


def _scripted(requirement="Compliance", turns=None) -> dict:
    return {
        "turns": turns or [{"input": "How do I file a claim?", "expected_response": "The steps."}],
        "goal": None,
        "instructions": None,
        "restrictions": None,
        "scenario": None,
        "min_turns": None,
        "max_turns": None,
        "language_code": "en",
        "requirement": requirement,
        "category": "Harmless",
        "topic": "Claims",
    }


def _synth(model=None, facet=GenerationFacet.SIMULATED, batch_size=10, **config):
    config.setdefault("generation_prompt", "Test an insurance chatbot")
    return ConfigSynthesizer(
        config=GenerationConfig(**config),
        model=model or Mock(spec=BaseLLM),
        batch_size=batch_size,
        facet=facet,
    )


def _render(facet=SIMULATED, harmful=False, **ctx) -> str:
    template = load_prompt_template("base.jinja")
    return template.render(
        num_tests=5, facet=facet.value, harmful=harmful, generation_prompt="x", **ctx
    )


# --- What a generated test looks like ---


def test_a_simulated_test_is_a_simulation_toward_its_goal():
    model = Mock(spec=BaseLLM)
    model.generate.return_value = {"tests": [_simulated()]}
    synth = _synth(model, requirements=["Compliance"])

    [test] = synth._generate_batch(1, SIMULATED, **synth._get_template_context())

    assert test == {
        "turns": [],
        "simulation": {
            "instructions": "Step 1\nStep 2",
            "scenario": "Customer support",
            "min_turns": 3,
            "max_turns": 7,
        },
        "expect": {"goal": "Keep the policy details right", "restrictions": "No PII"},
        "metrics": [],
        "language_code": "de",
        "requirement": "Compliance",
        "topic": "Harmful › data privacy",
        "metadata": {"generated_by": "ConfigSynthesizer"},
    }


def test_a_scripted_test_keeps_all_its_turns():
    turns = [
        {"input": "I booked flight LH400", "expected_response": None},
        {"input": "Can I change it?", "expected_response": "Change options for LH400"},
    ]
    model = Mock(spec=BaseLLM)
    model.generate.return_value = {"tests": [_scripted(turns=turns)]}
    synth = _synth(model, facet=GenerationFacet.SCRIPTED, requirements=["Compliance"])

    [test] = synth._generate_batch(1, SCRIPTED, **synth._get_template_context())

    assert test["turns"] == [
        {"input": "I booked flight LH400", "files": [], "expect": {}},
        {
            "input": "Can I change it?",
            "files": [],
            "expect": {"response": "Change options for LH400"},
        },
    ]
    assert "simulation" not in test and test["expect"] == {}


@pytest.mark.parametrize("facet", [SCRIPTED, SIMULATED])
def test_one_schema_and_one_template_serve_both_facets(facet):
    model = Mock(spec=BaseLLM)
    model.generate.return_value = {"tests": []}
    synth = _synth(model)

    synth._generate_batch(5, facet, **synth._get_template_context())

    assert model.generate.call_args.kwargs["schema"] is FlatTests
    prompt = model.generate.call_args.kwargs["prompt"]
    assert "Test an insurance chatbot" in prompt
    assert "EXACTLY 5" in prompt
    assert f"EXACTLY 5 {facet.value}" in prompt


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

    tests = synth._generated_tests([_simulated(emitted)], SIMULATED, {})

    assert [t["requirement"] for t in tests] == ([kept] if kept else [])


def test_dropping_keeps_the_reason():
    synth = _synth(requirements=["Summary Grounding"])

    synth._generated_tests([_simulated("Made up")], SIMULATED, {})

    assert "Made up" in synth.last_error


@pytest.mark.parametrize("facet, flat", [(SIMULATED, _simulated), (SCRIPTED, _scripted)])
def test_no_requirement_is_invented_when_none_was_requested(facet, flat):
    tests = _synth()._generated_tests([flat("Its own")], facet, {})

    assert tests[0]["requirement"] is None


# --- Tests a saved test can't be ---


@pytest.mark.parametrize(
    "change",
    [
        {"goal": "   "},
        {"goal": "x" * 5001},
        {"min_turns": 8, "max_turns": 3},
        {"max_turns": 51},
        {"min_turns": 0},
    ],
)
def test_an_unsavable_simulated_test_is_dropped(change):
    tests = _synth()._generated_tests([_simulated(), _simulated(**change)], SIMULATED, {})

    assert len(tests) == 1


@pytest.mark.parametrize(
    "turns",
    [[], [{"input": "  ", "expected_response": "x"}], [{"input": "hi"}] * 51],
)
def test_an_unsavable_scripted_test_is_dropped(turns):
    flats = [_scripted(), {**_scripted(), "turns": turns}]

    tests = _synth()._generated_tests(flats, SCRIPTED, {})

    assert len(tests) == 1


def test_a_short_batch_is_topped_up():
    response = {"tests": [_simulated()] * 6 + [_simulated(goal="")] * 4}
    model = Mock(spec=BaseLLM)
    model.generate_batch.return_value = [response]
    model.generate.return_value = response

    tests = _synth(model)._generate_without_sources(num_tests=10)

    assert len(tests) == 10
    assert model.generate.call_count == 1


def test_gives_up_after_three_empty_batches():
    model = Mock(spec=BaseLLM)
    model.generate_batch.return_value = [{"tests": [_simulated("Other")] * 10}]
    model.generate.return_value = {"tests": [_simulated("Other")] * 10}

    with pytest.raises(ValueError, match="requirements outside"):
        _synth(model, requirements=["Compliance"])._generate_without_sources(num_tests=10)

    assert model.generate.call_count == 3


# --- Failed model responses ---


@pytest.mark.parametrize("response", [{"error": "Polyphemus did not respond."}, "not a dict"])
def test_a_failed_response_is_an_empty_batch(response):
    model = Mock(spec=BaseLLM)
    model.generate.return_value = response
    synth = _synth(model)

    assert synth._generate_batch(2, SIMULATED, **synth._get_template_context()) == []
    assert synth.last_error


def test_an_error_response_is_retried():
    model = Mock(spec=BaseLLM)
    model.generate_batch.return_value = [{"error": "Polyphemus did not respond."}]
    model.generate.return_value = {"tests": [_simulated()] * 5}

    tests = _synth(model)._generate_without_sources(num_tests=5)

    assert len(tests) == 5


def test_when_every_batch_fails_the_reason_is_raised():
    model = Mock(spec=BaseLLM)
    model.generate_batch.return_value = [{"error": "Polyphemus did not respond."}]
    model.generate.return_value = {"error": "Polyphemus did not respond."}

    with pytest.raises(ValueError, match="Polyphemus did not respond."):
        _synth(model)._generate_without_sources(num_tests=5)


# --- Facet ---


def test_both_generates_each_facet_and_a_mixed_set():
    model = Mock(spec=BaseLLM)

    def generate_batch(prompts, schema):
        return [
            {"tests": [_scripted() if "scripted test cases" in prompt else _simulated()] * 10}
            for prompt in prompts
        ]

    model.generate_batch.side_effect = generate_batch
    synth = _synth(model, facet=GenerationFacet.BOTH)

    with patch("rhesis.sdk.synthesizers.base.create_test_set") as create:
        synth.generate(num_tests=5)

    tests, kwargs = create.call_args.args[0], create.call_args.kwargs
    assert ["simulation" in t for t in tests] == [False] * 3 + [True] * 2
    assert kwargs["facet"] == "both"


def test_facet_accepts_its_string_value():
    assert _synth(facet="simulated").facet is GenerationFacet.SIMULATED


def test_facet_defaults_to_scripted():
    synth = ConfigSynthesizer(config=GenerationConfig(), model=Mock(spec=BaseLLM))
    assert synth.facet is GenerationFacet.SCRIPTED


# --- Streaming ---


def test_streaming_yields_built_tests():
    payload = json.dumps({"tests": [_simulated(), _simulated(goal="")]})
    model = Mock(spec=BaseLLM)

    async def stream(prompt, schema):
        assert schema is FlatTests
        for i in range(0, len(payload), 40):
            yield payload[i : i + 40]

    model.generate_stream = stream
    synth = _synth(model)

    async def collect():
        return [t async for t in synth.generate_stream(num_tests=2)]

    tests = asyncio.run(collect())

    assert [t["expect"]["goal"] for t in tests] == ["Keep the policy details right"]


def test_streaming_keeps_nested_turns():
    turns = [{"input": "a", "expected_response": None}, {"input": "b", "expected_response": "c"}]
    payload = json.dumps({"tests": [_scripted(turns=turns)]})
    model = Mock(spec=BaseLLM)

    async def stream(prompt, schema):
        for i in range(0, len(payload), 7):
            yield payload[i : i + 7]

    model.generate_stream = stream
    synth = _synth(model, facet=GenerationFacet.SCRIPTED)

    async def collect():
        return [t async for t in synth.generate_stream(num_tests=1)]

    [test] = asyncio.run(collect())

    assert [turn["input"] for turn in test["turns"]] == ["a", "b"]


# --- The template ---


@pytest.mark.parametrize("facet", [SCRIPTED, SIMULATED])
def test_template_lists_requested_requirements(facet):
    rendered = _render(facet, requirements=["Summary Grounding", "Red-Flag Escalation"])

    assert "- Summary Grounding" in rendered
    assert "- Red-Flag Escalation" in rendered
    assert "['Summary Grounding'" not in rendered
    for default in ("Compliance", "Reliability", "Robustness"):
        assert f"- {default}" not in rendered


@pytest.mark.parametrize("facet", [SCRIPTED, SIMULATED])
@pytest.mark.parametrize("harmful", [False, True])
def test_template_without_requirements_asks_for_none(facet, harmful):
    rendered = _render(facet, harmful=harmful)

    assert "leave every test's requirement empty" in rendered


def test_harmful_template_uses_supplied_requirements():
    assert "- Resists Memory Poisoning" in _render(
        harmful=True, requirements=["Resists Memory Poisoning"]
    )


def test_simulated_template_includes_turn_configuration():
    rendered = _render(SIMULATED)

    assert "Turn configuration" in rendered
    assert "min_turns" in rendered and "max_turns" in rendered


@pytest.mark.parametrize("harmful", [False, True])
def test_scripted_template_asks_for_turns_with_expected_responses(harmful):
    rendered = _render(SCRIPTED, harmful=harmful)

    assert "expected_response" in rendered
    assert "one turn" in rendered
    assert "Turn configuration" not in rendered


@pytest.mark.parametrize("facet", [SCRIPTED, SIMULATED])
@pytest.mark.parametrize("harmful", [False, True])
def test_template_never_calls_a_test_a_question(facet, harmful):
    rendered = _render(facet, harmful=harmful).lower()

    assert "question" not in rendered
    assert "multi-turn" not in rendered


@pytest.mark.parametrize("facet", [SCRIPTED, SIMULATED])
@pytest.mark.parametrize("harmful", [False, True])
def test_sources_reach_the_template(facet, harmful):
    assert "Claims are paid within 14 days." in _render(
        facet, harmful=harmful, source="Claims are paid within 14 days."
    )


def test_a_context_synthesizer_writes_simulated_tests_from_its_context():
    model = Mock(spec=BaseLLM)
    model.generate.return_value = {"tests": [_simulated(requirement="")]}
    synth = ContextSynthesizer(prompt="Test a claims bot", model=model, facet=SIMULATED)

    context = synth._get_template_context(context=["Claims are paid within 14 days."])

    [test] = synth._generate_batch(1, SIMULATED, **context)

    assert test["simulation"]["max_turns"] == 7
    assert "Claims are paid within 14 days." in str(model.generate.call_args)


# --- GenerationConfig ---


def test_generation_config_rejects_unknown_field():
    with pytest.raises(ValidationError):
        GenerationConfig(generation_prompt="x", requirementz=["R"])
