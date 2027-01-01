"""What source-based generation does when the model fails, for both test types."""

import json
from unittest.mock import patch

import pytest

from rhesis.sdk.enums import TestType
from rhesis.sdk.models.base import BaseLLM, ModelCallRefused, ModelCallThrottled
from rhesis.sdk.services.chunker import IdentityChunker
from rhesis.sdk.services.extractor import SourceSpecification, SourceType
from rhesis.sdk.services.owasp_extractor import ReportSection
from rhesis.sdk.synthesizers import ConfigSynthesizer
from rhesis.sdk.synthesizers.base import TestGenerationError
from rhesis.sdk.synthesizers.config_synthesizer import GenerationConfig as SingleTurnConfig
from rhesis.sdk.synthesizers.multi_turn.base import GenerationConfig, MultiTurnSynthesizer
from rhesis.sdk.synthesizers.owasp_synthesizer import OWASPSynthesizer

FLAT_TEST = {
    "prompt_content": "How long?",
    "prompt_expected_response": "17 days",
    "prompt_language_code": "en",
    "test_configuration_goal": "Learn the deadline",
    "test_configuration_instructions": "1) Ask.",
    "test_configuration_restrictions": "",
    "test_configuration_scenario": "A customer",
    "test_configuration_min_turns": 2,
    "test_configuration_max_turns": 4,
    "requirement": "Accuracy",
    "category": "Harmless",
    "topic": "orders",
}


class HttpError(Exception):
    """Carries its status under the name that *attribute* gives: litellm and aiohttp differ."""

    def __init__(self, status: int, attribute: str = "status_code"):
        super().__init__(f"status {status}")
        setattr(self, attribute, status)


class RequestTooLarge(ModelCallRefused):
    http_status = 413


class ScriptedModel(BaseLLM):
    """Gives one test per prompt. ``fail`` maps a text in the prompt to what to raise."""

    def __init__(self, fail: dict[str, Exception], requirement: str = "Accuracy"):
        self.model_name = "scripted"
        self.fail = fail
        self.requirement = requirement
        self.calls = 0

    def load_model(self):
        return self

    def get_model_name(self):
        return self.model_name

    def generate(self, prompt, schema=None, **kwargs):
        self.calls += 1
        for text, error in self.fail.items():
            if text in prompt:
                raise error
        return {"tests": [{**FLAT_TEST, "requirement": self.requirement}]}

    def generate_batch(self, prompts, schema=None, **kwargs):
        return [self.generate(p) for p in prompts]

    async def generate_stream(self, prompt, schema=None, **kwargs):
        yield json.dumps(self.generate(prompt))


def _build(kind: str, model: BaseLLM, sources: int, **kwargs):
    config, synthesizer = {
        "single": (SingleTurnConfig, ConfigSynthesizer),
        "multi": (GenerationConfig, MultiTurnSynthesizer),
    }[kind]
    return synthesizer(
        config=config(generation_prompt="Shop", requirements=["Accuracy"]),
        model=model,
        sources=[
            SourceSpecification(
                name=f"S{i}",
                description="",
                type=SourceType.TEXT,
                metadata={"content": f"Fact <{i}>"},
            )
            for i in range(sources)
        ]
        or None,
        chunking_strategy=IdentityChunker(),
        **kwargs,
    )


def _names(tests) -> list[str]:
    metadata = [t["metadata"] if isinstance(t, dict) else t.metadata for t in tests]
    return [m["sources"][0]["name"] for m in metadata]


both_types = pytest.mark.parametrize("kind", ["single", "multi"])
no_naming = patch("rhesis.sdk.entities.test_set.TestSet.set_properties", lambda *_: None)


@both_types
@pytest.mark.parametrize(
    "error", [ModelCallRefused("limit"), HttpError(401), HttpError(404), HttpError(401, "status")]
)
def test_an_error_every_call_would_get_is_asked_once(kind, error):
    model = ScriptedModel({"Shop": error})

    with pytest.raises(Exception, match=str(error)):
        _build(kind, model, sources=20).generate(num_tests=20)

    assert model.calls == 1


def test_it_stops_the_batches_without_sources_too():
    model = ScriptedModel({"Shop": HttpError(401)})

    with pytest.raises(HttpError):
        _build("multi", model, sources=0, batch_size=10).generate(num_tests=50)

    assert model.calls == 1


@both_types
@pytest.mark.parametrize("error", [RuntimeError("down"), ModelCallThrottled("slow down")])
@no_naming
def test_it_gives_up_after_three_failing_sources_in_a_row(kind, error):
    model = ScriptedModel({f"<{i}>": error for i in range(3)})

    with pytest.raises(Exception, match=str(error)):
        _build(kind, model, sources=20).generate(num_tests=20)

    assert model.calls <= 3 * 4


@both_types
@no_naming
def test_tests_made_before_a_refusal_are_kept_and_the_metadata_counts_only_them(kind):
    model = ScriptedModel({"<1>": ModelCallRefused("limit")})

    test_set = _build(kind, model, sources=3).generate(num_tests=3)

    assert _names(test_set.tests) == ["S0"]
    assert test_set.metadata["documents_used"] == ["S0"]
    assert test_set.metadata["contexts_used"] == 1
    assert test_set.metadata["contexts_total"] == 3
    assert test_set.metadata["coverage_percent"] == 33
    assert test_set.metadata["tests_per_context"] == [1, 0, 0]


@both_types
@pytest.mark.parametrize("error", [RequestTooLarge("too large"), HttpError(403), HttpError(400)])
@no_naming
def test_an_error_about_one_prompt_does_not_stop_the_others(kind, error):
    model = ScriptedModel({"<0>": error})

    test_set = _build(kind, model, sources=3).generate(num_tests=3)

    assert _names(test_set.tests) == ["S1", "S2"]


@both_types
@pytest.mark.parametrize(
    "fail",
    [
        {"<1>": ModelCallRefused("daily limit")},
        {f"<{i}>": RuntimeError("daily limit") for i in (1, 2, 3)},
    ],
    ids=["refused", "three in a row"],
)
@pytest.mark.asyncio
async def test_a_stream_says_why_it_ends_early(kind, fail):
    model = ScriptedModel(fail)
    tests = []

    with pytest.raises(Exception, match="daily limit"):
        async for test in _build(kind, model, sources=5).generate_stream(num_tests=5):
            tests.append(test)

    assert _names(tests) == ["S0"]


@pytest.mark.parametrize("test_type", [TestType.SINGLE_TURN, TestType.MULTI_TURN])
@pytest.mark.parametrize("error", [HttpError(401), ModelCallRefused("limit")])
def test_owasp_raises_the_failure_and_stops(test_type, error):
    sections = [ReportSection(id=f"llm0{i}", name=f"Risk {i}", content="text") for i in range(1, 5)]
    model = ScriptedModel({"text": error})
    synthesizer = OWASPSynthesizer(purpose="Shop", model=model, test_type=test_type)
    synthesizer._sections = sections

    with pytest.raises(TestGenerationError) as raised:
        synthesizer.generate(num_tests=4)

    assert raised.value.__cause__ is error
    assert model.calls == 1


@both_types
@pytest.mark.asyncio
async def test_a_stream_goes_on_after_a_failing_source(kind):
    model = ScriptedModel({"<0>": RuntimeError("timed out")})

    tests = [t async for t in _build(kind, model, sources=2).generate_stream(num_tests=2)]

    assert _names(tests) == ["S1"]


@both_types
@pytest.mark.asyncio
async def test_a_stream_raises_when_no_source_gave_a_test(kind):
    error = HttpError(401)
    model = ScriptedModel({"Shop": error})

    with pytest.raises(HttpError):
        [t async for t in _build(kind, model, sources=5).generate_stream(num_tests=5)]

    assert model.calls == 1


@both_types
def test_tests_are_kept_when_naming_the_test_set_fails(kind):
    model = ScriptedModel({"descriptive name for a test set": ModelCallRefused("limit")})

    test_set = _build(kind, model, sources=1).generate(num_tests=1)

    assert len(test_set.tests) == 1
    assert "orders" in test_set.name


@both_types
@no_naming
def test_progress_is_reported_after_a_failing_source(kind):
    model = ScriptedModel({"<0>": RuntimeError("down")})
    seen = []

    _build(kind, model, sources=2).generate(num_tests=2, on_progress=lambda *p: seen.append(p))

    assert seen[0] == (0, 2)
    assert seen[-1] == (1, 2)


@both_types
def test_dropped_tests_are_the_reason_when_nothing_is_left(kind):
    model = ScriptedModel({}, requirement="Other")

    with pytest.raises(TestGenerationError, match="outside Accuracy: Other") as raised:
        _build(kind, model, sources=0).generate(num_tests=1)

    assert "Other" in raised.value.reason


@both_types
def test_asking_for_no_tests_is_an_error_with_sources_too(kind):
    with pytest.raises(TestGenerationError):
        _build(kind, ScriptedModel({}), sources=1).generate(num_tests=0)
