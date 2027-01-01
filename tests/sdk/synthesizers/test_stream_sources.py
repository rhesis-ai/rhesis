"""Streaming single-turn tests from sources."""

import json
import re
from unittest.mock import Mock, patch

import pytest

from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.services.chunker import IdentityChunker
from rhesis.sdk.services.extractor import SourceSpecification, SourceType
from rhesis.sdk.synthesizers import ConfigSynthesizer, PromptSynthesizer, Synthesizer
from rhesis.sdk.synthesizers.config_synthesizer import GenerationConfig

TEXTS = {
    "Refunds": "Refunds are possible within 17 days of delivery.",
    "Shipping": "Parcels to Madeira take 9 working days.",
}

FLAT_TEST = {
    "prompt_content": "How long?",
    "prompt_expected_response": "17 days",
    "prompt_language_code": "en",
    "requirement": "Accuracy",
    "category": "Harmless",
    "topic": "orders",
}


def _model(extra: int = 0):
    """A model that streams as many tests as the prompt asks for, plus *extra*."""
    model = Mock(spec=BaseLLM)
    model.prompts = []

    async def _stream(prompt, schema=None, **kwargs):
        model.prompts.append(prompt)
        asked = int(re.search(r"Generate EXACTLY (\d+)", prompt).group(1))
        yield json.dumps({"tests": [FLAT_TEST] * (asked + extra)})

    model.generate_stream = _stream
    return model


def _sources() -> list[SourceSpecification]:
    return [
        SourceSpecification(
            name=name, description=name, type=SourceType.TEXT, metadata={"content": text}
        )
        for name, text in TEXTS.items()
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "build",
    [
        lambda **kw: ConfigSynthesizer(config=GenerationConfig(generation_prompt="Shop"), **kw),
        lambda **kw: PromptSynthesizer(prompt="Shop", **kw),
        lambda **kw: Synthesizer(prompt="Shop", **kw),
    ],
    ids=["config", "prompt", "synthesizer"],
)
async def test_streamed_tests_use_and_name_their_source(build):
    model = _model(extra=2)
    synthesizer = build(model=model, sources=_sources(), chunking_strategy=IdentityChunker())

    tests = [t async for t in synthesizer.generate_stream(num_tests=3)]

    assert [TEXTS["Refunds"] in p for p in model.prompts] == [True, False]
    assert [TEXTS["Shipping"] in p for p in model.prompts] == [False, True]
    names = [t["metadata"]["sources"][0]["name"] for t in tests]
    assert sorted(names) == ["Refunds", "Refunds", "Shipping"]
    assert {t["test_type"] for t in tests} == {"Single-Turn"}


@pytest.mark.asyncio
async def test_streamed_tests_without_sources_name_none():
    model = _model()
    synthesizer = PromptSynthesizer(prompt="Shop", model=model)

    tests = [t async for t in synthesizer.generate_stream(num_tests=2)]

    assert len(tests) == 2
    assert all("sources" not in t["metadata"] for t in tests)


def test_one_failing_source_keeps_the_tests_of_the_others():
    def _reply(prompt):
        if TEXTS["Refunds"] in prompt:
            return {"error": "model is busy"}
        return {"tests": [FLAT_TEST]}

    model = Mock(spec=BaseLLM)
    model.generate.side_effect = lambda prompt, schema=None: _reply(prompt)
    model.generate_batch.side_effect = lambda prompts, schema=None: [_reply(p) for p in prompts]
    synthesizer = PromptSynthesizer(
        prompt="Shop", model=model, sources=_sources(), chunking_strategy=IdentityChunker()
    )

    with patch("rhesis.sdk.entities.test_set.TestSet.set_properties"):
        test_set = synthesizer.generate(num_tests=2)

    assert [t.metadata["sources"][0]["name"] for t in test_set.tests] == ["Shipping"]
