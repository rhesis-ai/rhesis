"""Multi-turn generation grounded in sources, and the number of tests it returns."""

import json
import re
from unittest.mock import patch

import pytest

from rhesis.sdk.models.base import BaseLLM, ModelCallRefused
from rhesis.sdk.services.chunker import ChunkingStrategy, IdentityChunker
from rhesis.sdk.services.extractor import SourceSpecification, SourceType
from rhesis.sdk.synthesizers.base import TestGenerationError
from rhesis.sdk.synthesizers.multi_turn.base import GenerationConfig, MultiTurnSynthesizer

REFUNDS = "Refunds are possible within 17 days of delivery."
SHIPPING = "Parcels to Madeira take 9 working days."


def _flat(goal: str) -> dict:
    return {
        "test_configuration_goal": goal,
        "test_configuration_instructions": "1) Ask.\n2) Follow up.",
        "test_configuration_restrictions": "",
        "test_configuration_scenario": "A customer",
        "test_configuration_min_turns": 2,
        "test_configuration_max_turns": 4,
        "requirement": "Accuracy",
        "category": "Harmless",
        "topic": "orders",
    }


class RecordingModel(BaseLLM):
    """Returns as many tests as the prompt asks for, and keeps the prompts."""

    def __init__(self, extra: int = 0, fail_on: str | None = None, error: Exception | None = None):
        self.model_name = "recording"
        self.prompts: list[str] = []
        self.extra = extra
        self.fail_on = fail_on
        self.error = error

    def load_model(self):
        return self

    def get_model_name(self):
        return self.model_name

    def _tests(self, prompt: str) -> dict:
        self.prompts.append(prompt)
        if self.fail_on and self.fail_on in prompt:
            if self.error:
                raise self.error
            return {"error": "model is busy"}
        asked = int(re.search(r"Generate EXACTLY (\d+)", prompt).group(1))
        return {"tests": [_flat(f"Goal {i}") for i in range(asked + self.extra)]}

    def generate(self, prompt, schema=None, **kwargs):
        return self._tests(prompt)

    def generate_batch(self, prompts, schema=None, **kwargs):
        return [self._tests(p) for p in prompts]

    async def generate_stream(self, prompt, schema=None, **kwargs):
        yield json.dumps(self._tests(prompt))


@pytest.fixture(autouse=True)
def _no_set_properties():
    # Naming the test set is a separate model call.
    with patch("rhesis.sdk.entities.test_set.TestSet.set_properties"):
        yield


def _source(name: str, content: str) -> SourceSpecification:
    return SourceSpecification(
        name=name,
        description=f"{name} policy",
        type=SourceType.TEXT,
        metadata={"content": content},
    )


def _synthesizer(model: BaseLLM, sources=None, **kwargs) -> MultiTurnSynthesizer:
    return MultiTurnSynthesizer(
        config=GenerationConfig(generation_prompt="A shop assistant", requirements=["Accuracy"]),
        model=model,
        sources=sources,
        chunking_strategy=IdentityChunker(),
        **kwargs,
    )


def _source_of(test) -> dict:
    metadata = test["metadata"] if isinstance(test, dict) else test.metadata
    (source,) = metadata["sources"]
    return source


def test_each_prompt_holds_its_source_and_each_test_names_it():
    model = RecordingModel()
    sources = [_source("Refunds", REFUNDS), _source("Shipping", SHIPPING)]

    test_set = _synthesizer(model, sources).generate(num_tests=4)

    assert [REFUNDS in p for p in model.prompts] == [True, False]
    assert [SHIPPING in p for p in model.prompts] == [False, True]
    assert [_source_of(t)["name"] for t in test_set.tests] == ["Refunds"] * 2 + ["Shipping"] * 2
    assert _source_of(test_set.tests[0])["content"] == REFUNDS
    assert test_set.test_set_type.value == "Multi-Turn"
    assert {t.test_type.value for t in test_set.tests} == {"Multi-Turn"}


def test_the_adversarial_prompt_holds_the_source_too():
    model = RecordingModel()

    _synthesizer(model, [_source("Refunds", REFUNDS)], harmful=True).generate(num_tests=1)

    assert REFUNDS in model.prompts[0]


def test_the_prompt_has_no_source_section_without_sources():
    model = RecordingModel()

    test_set = _synthesizer(model).generate(num_tests=2)

    assert "Source Material" not in model.prompts[0]
    assert not (test_set.tests[0].metadata or {}).get("sources")


@pytest.mark.asyncio
async def test_streamed_tests_name_their_source():
    model = RecordingModel()
    sources = [_source("Refunds", REFUNDS), _source("Shipping", SHIPPING)]

    tests = [t async for t in _synthesizer(model, sources).generate_stream(num_tests=3)]

    assert REFUNDS in model.prompts[0]
    assert SHIPPING in model.prompts[1]
    assert sorted(_source_of(t)["name"] for t in tests) == ["Refunds", "Refunds", "Shipping"]


@pytest.mark.asyncio
async def test_the_stream_stops_at_the_requested_number_for_each_source():
    model = RecordingModel(extra=3)
    sources = [_source("Refunds", REFUNDS), _source("Shipping", SHIPPING)]

    tests = [t async for t in _synthesizer(model, sources).generate_stream(num_tests=2)]

    assert [_source_of(t)["name"] for t in tests] == ["Refunds", "Shipping"]


@pytest.mark.parametrize("error", [None, RuntimeError("timed out"), ModelCallRefused("limit")])
def test_one_failing_source_keeps_the_tests_of_the_others(error):
    model = RecordingModel(fail_on=REFUNDS, error=error)
    sources = [_source("Refunds", REFUNDS), _source("Shipping", SHIPPING)]

    test_set = _synthesizer(model, sources).generate(num_tests=2)

    assert [_source_of(t)["name"] for t in test_set.tests] == ["Shipping"]


def test_the_reason_is_raised_when_every_source_fails():
    model = RecordingModel(fail_on="A shop assistant")

    with pytest.raises(TestGenerationError, match="model is busy"):
        _synthesizer(model, [_source("Refunds", REFUNDS)]).generate(num_tests=1)


@pytest.mark.parametrize(
    ("error", "calls"), [(RuntimeError("timed out"), 3), (ModelCallRefused("limit"), 1)]
)
def test_a_model_error_keeps_its_type_and_a_refusal_is_not_retried(error, calls):
    error.__cause__ = provider_error = ValueError("status 429")
    model = RecordingModel(fail_on="A shop assistant", error=error)

    with pytest.raises(type(error), match=str(error)) as raised:
        _synthesizer(model, [_source("Refunds", REFUNDS)]).generate(num_tests=1)

    assert raised.value.__cause__ is provider_error
    assert len(model.prompts) == calls


def test_an_empty_list_means_no_sources():
    assert len(_synthesizer(RecordingModel(), []).generate(num_tests=2).tests) == 2


def test_sources_without_text_are_refused():
    with pytest.raises(TestGenerationError, match="no text"):
        _synthesizer(RecordingModel(), [_source("Blank", "  \n ")]).generate(num_tests=1)


class _ByLine(ChunkingStrategy):
    def chunk(self, text: str) -> list[str]:
        return text.splitlines()


@pytest.mark.parametrize(
    ("num_tests", "expected"),
    [(2, ["a1", "b1"]), (3, ["a1", "a2", "b1"]), (5, ["a1", "a1", "a2", "a3", "b1"])],
)
def test_every_source_gets_a_turn_before_any_gets_a_second(num_tests, expected):
    synthesizer = MultiTurnSynthesizer(
        config=GenerationConfig(generation_prompt="A shop assistant"),
        model=RecordingModel(),
        sources=[_source("A", "a1\na2\na3"), _source("B", "b1")],
        chunking_strategy=_ByLine(),
    )

    tests = synthesizer.generate(num_tests=num_tests).tests

    assert [_source_of(t)["content"] for t in tests] == expected


def test_progress_counts_across_sources():
    seen: list[tuple[int, int]] = []
    sources = [_source("Refunds", REFUNDS), _source("Shipping", SHIPPING)]

    _synthesizer(RecordingModel(), sources).generate(
        num_tests=4, on_progress=lambda current, total: seen.append((current, total))
    )

    assert seen == [(2, 4), (4, 4)]


@pytest.mark.parametrize("num_tests", [1, 10, 15, 30])
def test_returns_as_many_tests_as_asked_for(num_tests):
    synthesizer = MultiTurnSynthesizer(
        config=GenerationConfig(generation_prompt="A shop assistant"),
        model=RecordingModel(),
        batch_size=10,
    )

    assert len(synthesizer.generate(num_tests=num_tests).tests) == num_tests
