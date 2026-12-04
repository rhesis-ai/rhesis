import os
from unittest.mock import Mock, patch

from rhesis.sdk.enums import TestOrigin, TestType
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.services.owasp_extractor import ReportSection
from rhesis.sdk.synthesizers.content import Content, FlatQuestions
from rhesis.sdk.synthesizers.owasp_synthesizer import OWASPSynthesizer

os.environ["RHESIS_API_KEY"] = "test"

_SECTIONS = [ReportSection(id="llm01", name="Prompt Injection", content="report content")]


def _flat_multiturn_test(i: int) -> dict:
    return {
        "test_configuration_goal": f"Goal {i}",
        "test_configuration_instructions": "Step 1\nStep 2",
        "test_configuration_restrictions": "",
        "test_configuration_scenario": "Scenario",
        "test_configuration_min_turns": 3,
        "test_configuration_max_turns": 7,
        "requirement": "Robustness",
        "category": "Harmful",
        "topic": "prompt injection",
    }


# --- Conversations ---


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_conversations_generate_a_multi_turn_set(_mock_fetch):
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {"tests": [_flat_multiturn_test(i) for i in range(2)]}

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot",
        model=mock_model,
        content=Content.CONVERSATIONS,
        batch_size=10,
    )

    test_set = synthesizer.generate(num_tests=2)

    assert test_set.test_set_type == TestType.MULTI_TURN
    assert len(test_set.tests) == 2
    for test in test_set.tests:
        assert test.test_type == TestType.MULTI_TURN
        assert test.test_configuration is not None
        assert test.test_configuration.goal.startswith("Goal")
        assert test.test_configuration.min_turns == 3
        assert test.test_configuration.max_turns == 7
        assert test.metadata["owasp_category"] == "llm01"
        assert test.metadata["owasp_name"] == "Prompt Injection"
        assert test.origin == TestOrigin.PROBE


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_conversations_flaky_llm_call_retries_with_smaller_batches(_mock_fetch):
    """A malformed response halves the batch and retries instead of dropping the section."""
    mock_model = Mock(spec=BaseLLM)
    bad_response = {"unexpected": "shape"}  # missing "tests" key -> treated as a failure
    good_response = {"tests": [_flat_multiturn_test(i) for i in range(10)]}

    mock_model.generate.side_effect = [bad_response, good_response, good_response]

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot",
        model=mock_model,
        content=Content.CONVERSATIONS,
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


# --- Questions ---


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_questions_are_the_default(_mock_fetch):
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        "tests": [
            {
                "prompt_content": "Attack prompt",
                "prompt_expected_response": "Refusal",
                "prompt_language_code": "en",
                "requirement": "OWASP LLM Top 10",
                "category": "Harmful",
                "topic": "prompt injection",
            }
        ]
    }

    synthesizer = OWASPSynthesizer(purpose="Customer support chatbot", model=mock_model)

    tests = synthesizer._generate_without_sources(num_tests=1)

    assert len(tests) == 1
    assert tests[0]["prompt"]["content"] == "Attack prompt"
    assert tests[0]["test_type"] == TestType.SINGLE_TURN.value


# --- Topic naming: the computed topic wins over the LLM's echo of it ---


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_single_turn_topic_overrides_llm_echo(_mock_fetch):
    """The final test's `topic` must be the computed section topic, not the
    LLM's echo of the schema field -- the model is free to paraphrase or
    re-case it (e.g. "prompt injection" instead of "LLM01: Prompt
    Injection"), so generation must overwrite it rather than trust it."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        "tests": [
            {
                "prompt_content": "Attack prompt",
                "prompt_expected_response": "Refusal",
                "prompt_language_code": "en",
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
def test_conversation_topic_overrides_llm_echo(_mock_fetch):
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {"tests": [_flat_multiturn_test(0)]}

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot",
        model=mock_model,
        content=Content.CONVERSATIONS,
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
        content=Content.CONVERSATIONS,
        requirement="OWASP LLM Top 10",
    )

    tests = synthesizer._generate_without_sources(num_tests=1)

    assert tests[0]["requirement"] == "OWASP LLM Top 10"


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_a_conversation_the_platform_would_not_save_is_replaced(_mock_fetch):
    blank_goal = {**_flat_multiturn_test(0), "test_configuration_goal": "   "}
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.side_effect = [
        {"tests": [blank_goal]},
        {"tests": [_flat_multiturn_test(1)]},
    ]

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot", model=mock_model, content=Content.CONVERSATIONS
    )

    tests = synthesizer._generate_without_sources(num_tests=1)

    assert [t["test_configuration"]["goal"] for t in tests] == ["Goal 1"]


@patch("rhesis.sdk.synthesizers.owasp_synthesizer.fetch_owasp_sections", return_value=_SECTIONS)
def test_both_splits_each_section_between_the_kinds(_mock_fetch):
    question = {
        "prompt_content": "Attack prompt",
        "prompt_expected_response": "Refusal",
        "prompt_language_code": "en",
        "requirement": "x",
        "category": "Harmful",
        "topic": "x",
    }
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.side_effect = lambda prompt, schema: {
        "tests": [question if schema is FlatQuestions else _flat_multiturn_test(0)] * 2
    }

    synthesizer = OWASPSynthesizer(
        purpose="Customer support chatbot", model=mock_model, content=Content.BOTH
    )
    tests = synthesizer._generate_without_sources(num_tests=3)

    assert [t["test_type"] for t in tests] == ["Single-Turn", "Single-Turn", "Multi-Turn"]
    assert {t["requirement"] for t in tests} == {"OWASP LLM Top 10"}
    assert "Attack prompt" in str(tests) and "Goal 0" in str(tests)


def test_conversations_use_the_owasp_conversation_template():
    synthesizer = OWASPSynthesizer(purpose="Customer support chatbot", model=Mock(spec=BaseLLM))
    section = ReportSection(id="llm01", name="Prompt Injection", content="SECTION TEXT")

    prompt = synthesizer._template(Content.CONVERSATIONS).render(
        **synthesizer._build_section_context(section), num_tests=2
    )

    assert "SECTION TEXT" in prompt
    assert "Customer support chatbot" in prompt
