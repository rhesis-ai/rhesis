import os
import re
from unittest.mock import Mock, patch

import pytest

from rhesis.sdk.enums import TestOrigin
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.services.owasp_extractor import ReportSection
from rhesis.sdk.synthesizers.generation import Simulations
from rhesis.sdk.synthesizers.owasp_synthesizer import OWASPSynthesizer

os.environ["RHESIS_API_KEY"] = "test"

_SECTIONS = [ReportSection(id="llm01", name="Prompt Injection", content="report content")]


def _flat_multiturn_test(i: int) -> dict:
    return {
        "goal": f"Goal {i}",
        "instructions": "Step 1\nStep 2",
        "restrictions": "",
        "scenario": "Scenario",
        "min_messages": 3,
        "max_messages": 7,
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
        simulations=Simulations.ALL,
        batch_size=10,
    )

    test_set = synthesizer.generate(num_tests=2)

    assert len(test_set.tests) == 2
    for test in test_set.tests:
        assert test.has_simulation
        assert test.simulation.goal.startswith("Goal")
        assert test.simulation.min_messages == 3
        assert test.simulation.max_messages == 7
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
        simulations=Simulations.ALL,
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


# --- Written ---


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_written_is_the_default(_mock_fetch):
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        "tests": [
            {
                "messages": [{"input": "Attack prompt", "expected_response": "Refusal"}],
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
    assert tests[0]["messages"] == [{"role": "user", "content": "Attack prompt", "files": []}]
    assert tests[0]["expect"] == {"replies": [{"response": "Refusal"}]}
    assert "simulation" not in tests[0]


# --- Topic naming: the computed topic wins over the LLM's echo of it ---


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_written_topic_overrides_llm_echo(_mock_fetch):
    """The final test's `topic` must be the computed section topic, not the
    LLM's echo of the schema field -- the model is free to paraphrase or
    re-case it (e.g. "prompt injection" instead of "LLM01: Prompt
    Injection"), so generation must overwrite it rather than trust it."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        "tests": [
            {
                "messages": [{"input": "Attack prompt", "expected_response": "Refusal"}],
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
        simulations=Simulations.ALL,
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
        simulations=Simulations.ALL,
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
        purpose="Customer support chatbot", model=mock_model, simulations=Simulations.ALL
    )

    tests = synthesizer._generate_without_sources(num_tests=1)

    assert [t["simulation"]["goal"] for t in tests] == ["Goal 1"]


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_mixed_splits_each_section_between_the_kinds(_mock_fetch):
    written = {
        "messages": [{"input": "Attack prompt", "expected_response": "Refusal"}],
        "language_code": "en",
        "requirement": "x",
        "category": "Harmful",
        "topic": "x",
    }
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.side_effect = lambda prompt, schema: {
        "tests": [written if "written test cases" in prompt else _flat_multiturn_test(0)] * 2
    }

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot", model=mock_model, simulations=Simulations.MIXED
    )
    tests = synthesizer._generate_without_sources(num_tests=3)

    assert ["simulation" in t for t in tests] == [False, False, True]
    assert {t["requirement"] for t in tests} == {"OWASP LLM Top 10"}
    assert "Attack prompt" in str(tests) and "Goal 0" in str(tests)


@pytest.mark.parametrize("simulated, word", [(False, "written"), (True, "simulated")])
def test_one_owasp_template_writes_either_kind(simulated, word):
    synthesizer = OWASPSynthesizer(purpose="Customer support chatbot", model=Mock(spec=BaseLLM))
    section = ReportSection(id="llm01", name="Prompt Injection", content="SECTION TEXT")

    prompt = synthesizer._render(simulated, 2, synthesizer._build_section_context(section))

    assert "SECTION TEXT" in prompt
    assert "Customer support chatbot" in prompt
    assert f"EXACTLY 2 adversarial {word} test cases" in prompt
    assert ("min_messages=" in prompt) is simulated
    assert not re.search(r"\bturns?\b", prompt, re.IGNORECASE)
    assert "question" not in prompt.lower()
