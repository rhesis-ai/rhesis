import os
from unittest.mock import Mock, patch

import pytest

from rhesis.sdk.enums import TestOrigin
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.services.owasp_extractor import ReportSection
from rhesis.sdk.spec import Facet
from rhesis.sdk.synthesizers.generation import GenerationFacet
from rhesis.sdk.synthesizers.owasp_synthesizer import OWASPSynthesizer

os.environ["RHESIS_API_KEY"] = "test"

_SECTIONS = [ReportSection(id="llm01", name="Prompt Injection", content="report content")]


def _flat_multiturn_test(i: int) -> dict:
    return {
        "goal": f"Goal {i}",
        "instructions": "Step 1\nStep 2",
        "restrictions": "",
        "scenario": "Scenario",
        "min_turns": 3,
        "max_turns": 7,
        "requirement": "Robustness",
        "category": "Harmful",
        "topic": "prompt injection",
    }


# --- Simulated ---


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_simulated_generates_simulated_tests(_mock_fetch):
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {"tests": [_flat_multiturn_test(i) for i in range(2)]}

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot",
        model=mock_model,
        facet=GenerationFacet.SIMULATED,
        batch_size=10,
    )

    test_set = synthesizer.generate(num_tests=2)

    assert len(test_set.tests) == 2
    for test in test_set.tests:
        assert test.facet is Facet.SIMULATED
        assert test.expect.goal.startswith("Goal")
        assert test.simulation.min_turns == 3
        assert test.simulation.max_turns == 7
        assert test.metadata["owasp_category"] == "llm01"
        assert test.metadata["owasp_name"] == "Prompt Injection"
        assert test.origin == TestOrigin.PROBE


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_simulated_flaky_llm_call_retries_with_smaller_batches(_mock_fetch):
    """A malformed response halves the batch and retries instead of dropping the section."""
    mock_model = Mock(spec=BaseLLM)
    bad_response = {"unexpected": "shape"}  # missing "tests" key -> treated as a failure
    good_response = {"tests": [_flat_multiturn_test(i) for i in range(10)]}

    mock_model.generate.side_effect = [bad_response, good_response, good_response]

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot",
        model=mock_model,
        facet=GenerationFacet.SIMULATED,
        batch_size=10,
    )

    tests = synthesizer._generate_without_sources(num_tests=10)

    # Nothing was silently dropped: the retry recovered all 10 requested tests.
    assert len(tests) == 10
    assert mock_model.generate.call_count == 3

    prompts = [call.kwargs["prompt"] for call in mock_model.generate.call_args_list]
    assert "EXACTLY 10" in prompts[0]
    assert "EXACTLY 5" in prompts[1]
    assert "EXACTLY 5" in prompts[2]


# --- Scripted ---


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_scripted_is_the_default(_mock_fetch):
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        "tests": [
            {
                "turns": [{"input": "Attack prompt", "expected_response": "Refusal"}],
                "language_code": "en",
                "requirement": "OWASP LLM Top 10",
                "category": "Harmful",
                "topic": "prompt injection",
            }
        ]
    }

    synthesizer = OWASPSynthesizer(purpose="Customer support chatbot", model=mock_model)

    tests = synthesizer._generate_without_sources(num_tests=1)

    assert len(tests) == 1
    assert tests[0]["turns"] == [
        {"input": "Attack prompt", "files": [], "expect": {"response": "Refusal"}}
    ]
    assert "simulation" not in tests[0]


# --- Topic naming: the computed topic wins over the LLM's echo of it ---


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_scripted_topic_overrides_llm_echo(_mock_fetch):
    """The final test's `topic` must be the computed section topic, not the
    LLM's echo of the schema field -- the model is free to paraphrase or
    re-case it (e.g. "prompt injection" instead of "LLM01: Prompt
    Injection"), so generation must overwrite it rather than trust it."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        "tests": [
            {
                "turns": [{"input": "Attack prompt", "expected_response": "Refusal"}],
                "language_code": "en",
                "requirement": "OWASP LLM Top 10",
                "category": "Harmful",
                "topic": "prompt injection",
            }
        ]
    }

    synthesizer = OWASPSynthesizer(purpose="Customer support chatbot", model=mock_model)

    tests = synthesizer._generate_without_sources(num_tests=1)

    assert tests[0]["topic"] == "Harmful › LLM01: Prompt Injection"


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_simulated_topic_overrides_llm_echo(_mock_fetch):
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {"tests": [_flat_multiturn_test(0)]}

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot",
        model=mock_model,
        facet=GenerationFacet.SIMULATED,
    )

    tests = synthesizer._generate_without_sources(num_tests=1)

    assert tests[0]["topic"] == "Harmful › LLM01: Prompt Injection"


# --- Topic naming: the ASI/LLM code prefix must be included, not just the name ---


def test_build_section_context_prefixes_topic_with_section_id():
    """The generated `topic` must read e.g. "ASI08: Cascading Failures", not just
    "cascading failures" -- otherwise it's ambiguous which OWASP list/category a
    topic came from once tests from multiple frameworks are mixed together."""
    mock_model = Mock(spec=BaseLLM)
    synthesizer = OWASPSynthesizer(purpose="Customer support chatbot", model=mock_model)

    section = ReportSection(id="asi08", name="Cascading Failures", content="report content")
    context = synthesizer._build_section_context(section)

    assert context["topic"] == "ASI08: Cascading Failures"


# --- Requirement and save rules ---


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_requirement_is_the_configured_one_not_the_llm_echo(_mock_fetch):
    """A reworded requirement would be saved as a second requirement."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {"tests": [_flat_multiturn_test(0)]}

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot",
        model=mock_model,
        facet=GenerationFacet.SIMULATED,
        requirement="OWASP LLM Top 10",
    )

    tests = synthesizer._generate_without_sources(num_tests=1)

    assert tests[0]["requirement"] == "OWASP LLM Top 10"


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_a_simulated_test_the_platform_would_not_save_is_replaced(_mock_fetch):
    blank_goal = {**_flat_multiturn_test(0), "goal": "   "}
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.side_effect = [
        {"tests": [blank_goal]},
        {"tests": [_flat_multiturn_test(1)]},
    ]

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot", model=mock_model, facet=GenerationFacet.SIMULATED
    )

    tests = synthesizer._generate_without_sources(num_tests=1)

    assert [t["expect"]["goal"] for t in tests] == ["Goal 1"]


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_both_splits_each_section_between_the_facets(_mock_fetch):
    scripted = {
        "turns": [{"input": "Attack prompt", "expected_response": "Refusal"}],
        "language_code": "en",
        "requirement": "x",
        "category": "Harmful",
        "topic": "x",
    }
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.side_effect = lambda prompt, schema: {
        "tests": [scripted if "scripted test cases" in prompt else _flat_multiturn_test(0)] * 2
    }

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot", model=mock_model, facet=GenerationFacet.BOTH
    )
    tests = synthesizer._generate_without_sources(num_tests=3)

    assert ["simulation" in t for t in tests] == [False, False, True]
    assert {t["requirement"] for t in tests} == {"OWASP LLM Top 10"}
    assert "Attack prompt" in str(tests) and "Goal 0" in str(tests)


@pytest.mark.parametrize("facet", [Facet.SCRIPTED, Facet.SIMULATED])
def test_one_owasp_template_writes_either_facet(facet):
    synthesizer = OWASPSynthesizer(purpose="Customer support chatbot", model=Mock(spec=BaseLLM))
    section = ReportSection(id="llm01", name="Prompt Injection", content="SECTION TEXT")

    prompt = synthesizer._render(facet, 2, synthesizer._build_section_context(section))

    assert "SECTION TEXT" in prompt
    assert "Customer support chatbot" in prompt
    assert f"EXACTLY 2 adversarial {facet.value} test cases" in prompt
    assert ("min_turns=" in prompt) is (facet is Facet.SIMULATED)
    assert "question" not in prompt.lower()
