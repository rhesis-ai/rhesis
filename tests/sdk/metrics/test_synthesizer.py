"""Tests for MetricSynthesizer."""

import os
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from rhesis.sdk.metrics.synthesizer import (
    GeneratedMetric,
    GeneratedMetricRejected,
    ImprovedMetric,
    MetricSynthesizer,
)
from rhesis.sdk.models.base import BaseLLM

os.environ["RHESIS_API_KEY"] = "test"


# ── Initialization ────────────────────────────────────────────────


def test_init_with_model_instance():
    """MetricSynthesizer accepts a BaseLLM instance."""
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    assert synth.model is mock_model


@patch("rhesis.sdk.metrics.synthesizer.get_model")
def test_init_with_none_model(mock_get_model):
    """model=None falls back to get_model(None)."""
    mock_model = Mock(spec=BaseLLM)
    mock_get_model.return_value = mock_model

    synth = MetricSynthesizer(model=None)

    mock_get_model.assert_called_once_with(None)
    assert synth.model is mock_model


@patch("rhesis.sdk.metrics.synthesizer.get_model")
def test_init_with_string_model(mock_get_model):
    """A string model name is resolved via get_model()."""
    mock_model = Mock(spec=BaseLLM)
    mock_get_model.return_value = mock_model

    synth = MetricSynthesizer(model="vertex_ai/gemini-2.0-flash")

    mock_get_model.assert_called_once_with("vertex_ai/gemini-2.0-flash")
    assert synth.model is mock_model


# ── Template ──────────────────────────────────────────────────────


def test_prompt_template_loads():
    """The Jinja template loads without errors."""
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    assert synth.prompt_template is not None


def test_prompt_template_renders_user_prompt():
    """The template includes the user-supplied prompt text."""
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    rendered = synth.prompt_template.render(prompt="Check for hallucinations")
    assert "Check for hallucinations" in rendered


def test_prompt_template_contains_naming_convention():
    """The template instructs the LLM to use Title Case names."""
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    rendered = synth.prompt_template.render(prompt="test")
    assert "Title Case" in rendered


# ── generate() ────────────────────────────────────────────────────

_NUMERIC_RESPONSE = {
    "name": "Factual Accuracy",
    "description": "Measures factual accuracy of the response.",
    "evaluation_prompt": "Evaluate the response for factual accuracy.",
    "evaluation_steps": "1. Read the response.\n2. Assign a score.",
    "reasoning": "Cite the specific claims that drove the score.",
    "explanation": "A failing score means the endpoint states unsupported facts.",
    "score_type": "numeric",
    "min_score": 1.0,
    "max_score": 5.0,
    "threshold": 3.0,
    "threshold_operator": ">=",
    "categories": None,
    "passing_categories": None,
}

_CATEGORICAL_RESPONSE = {
    "name": "Tone Appropriateness",
    "description": "Checks if the response tone is appropriate.",
    "evaluation_prompt": "Classify the tone of the response.",
    "evaluation_steps": "1. Read the response.\n2. Pick the closest category.",
    "reasoning": "Quote the phrasing that determined the category.",
    "explanation": "An inappropriate result means the tone breaches brand guidance.",
    "score_type": "categorical",
    "min_score": None,
    "max_score": None,
    "threshold": None,
    "threshold_operator": None,
    "categories": ["appropriate", "inappropriate"],
    "passing_categories": ["appropriate"],
}


def test_generate_returns_dict_from_dict_response():
    """When model.generate returns a dict, generate() returns it directly."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)

    synth = MetricSynthesizer(model=mock_model)
    result = synth.generate("Measure factual accuracy on a 1-5 scale")

    assert isinstance(result, dict)
    assert result["name"] == "Factual Accuracy"
    assert result["score_type"] == "numeric"
    assert result["threshold"] == 3.0


def test_generate_returns_dict_from_pydantic_response():
    """When model.generate returns a Pydantic model, generate() returns its dict."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = GeneratedMetric(**_CATEGORICAL_RESPONSE)

    synth = MetricSynthesizer(model=mock_model)
    result = synth.generate("Check if response tone is appropriate")

    assert isinstance(result, dict)
    assert result["name"] == "Tone Appropriateness"
    assert result["score_type"] == "categorical"
    assert result["categories"] == ["appropriate", "inappropriate"]
    assert result["passing_categories"] == ["appropriate"]


def test_generate_raises_on_error_response():
    """When the LLM returns an error dict, generate() raises RuntimeError."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {"error": "Rate limit exceeded"}

    synth = MetricSynthesizer(model=mock_model)

    with pytest.raises(RuntimeError, match="Rate limit exceeded"):
        synth.generate("anything")


def test_generate_passes_schema_to_model():
    """generate() passes GeneratedMetric as the schema to model.generate()."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)

    synth = MetricSynthesizer(model=mock_model)
    synth.generate("test prompt")

    call_kwargs = mock_model.generate.call_args
    assert call_kwargs.kwargs.get("schema") is GeneratedMetric


def test_generate_prompt_includes_user_text():
    """The rendered prompt sent to the model includes the user's text."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)

    synth = MetricSynthesizer(model=mock_model)
    synth.generate("measure hallucination rate")

    prompt_arg = mock_model.generate.call_args.args[0]
    assert "measure hallucination rate" in prompt_arg


def test_generate_numeric_metric_fields():
    """A numeric metric response includes all required numeric fields."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)

    synth = MetricSynthesizer(model=mock_model)
    result = synth.generate("numeric metric")

    assert result["min_score"] == 1.0
    assert result["max_score"] == 5.0
    assert result["threshold"] == 3.0
    assert result["threshold_operator"] == ">="
    assert result["categories"] is None


def test_generate_categorical_metric_fields():
    """A categorical metric response includes categories and passing_categories."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_CATEGORICAL_RESPONSE)

    synth = MetricSynthesizer(model=mock_model)
    result = synth.generate("categorical metric")

    assert result["categories"] == ["appropriate", "inappropriate"]
    assert result["passing_categories"] == ["appropriate"]
    assert result["min_score"] is None
    assert result["threshold"] is None


# ── Rules the platform enforces on save ──────────────────────────


def test_schema_offers_only_the_valid_operators_and_score_types():
    """Structured output can then only produce values the platform accepts."""
    schema = GeneratedMetric.model_json_schema()
    defs = schema.get("$defs", {})

    def enum_of(field):
        prop = schema["properties"][field]
        options = prop.get("anyOf", [prop])
        for option in options:
            target = defs.get(option.get("$ref", "").split("/")[-1], option)
            if "enum" in target:
                return set(target["enum"])
        return set(prop.get("enum", []))

    assert enum_of("score_type") == {"binary", "numeric", "categorical"}
    assert enum_of("threshold_operator") == {"=", "<", ">", "<=", ">=", "!="}


@pytest.mark.parametrize(
    "change",
    [
        {"max_score": None},
        {"min_score": None},
        {"threshold": None},
        {"threshold_operator": ">-1.5"},
        {"score_type": "pass_fail"},
    ],
)
def test_a_numeric_metric_the_platform_would_reject_is_invalid(change):
    with pytest.raises(ValidationError):
        GeneratedMetric(**{**_NUMERIC_RESPONSE, **change})


@pytest.mark.parametrize(
    "change",
    [{"categories": ["only one"]}, {"categories": None}, {"passing_categories": []}],
)
def test_a_categorical_metric_the_platform_would_reject_is_invalid(change):
    with pytest.raises(ValidationError):
        GeneratedMetric(**{**_CATEGORICAL_RESPONSE, **change})


def test_a_rejected_metric_is_sent_back_once_with_the_reason():
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.side_effect = [
        {**_NUMERIC_RESPONSE, "max_score": None},
        dict(_NUMERIC_RESPONSE),
    ]

    result = MetricSynthesizer(model=mock_model).generate("numeric metric")

    assert result["max_score"] == 5.0
    retry_prompt = mock_model.generate.call_args_list[1].args[0]
    assert "max_score required for numeric metrics" in retry_prompt


def test_a_metric_rejected_twice_raises_with_the_reasons():
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {**_NUMERIC_RESPONSE, "max_score": None}

    with pytest.raises(GeneratedMetricRejected, match="max_score required"):
        MetricSynthesizer(model=mock_model).generate("numeric metric")
    assert mock_model.generate.call_count == 2


def test_improve_sends_a_rejected_metric_back_too():
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.side_effect = [
        {**_CATEGORICAL_RESPONSE, "passing_categories": []},
        dict(_CATEGORICAL_RESPONSE),
    ]

    result = MetricSynthesizer(model=mock_model).improve(dict(_CATEGORICAL_RESPONSE), "stricter")

    assert result["passing_categories"] == ["appropriate"]


def test_improving_a_binary_metric_keeps_it_binary():
    binary = {**_NUMERIC_RESPONSE, "score_type": "binary", "threshold_operator": "="}
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(binary)

    result = MetricSynthesizer(model=mock_model).improve(dict(binary), "clearer wording")

    assert result["score_type"] == "binary"
    assert mock_model.generate.call_count == 1


def test_a_generated_numeric_metric_without_an_operator_gets_the_platform_default():
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {**_NUMERIC_RESPONSE, "threshold_operator": None}

    result = MetricSynthesizer(model=mock_model).generate("numeric metric")

    assert result["threshold_operator"] == ">="


def test_improving_without_an_operator_keeps_the_stored_one():
    """Filling in ">=" here would invert a "lower is better" metric."""
    existing = {**_NUMERIC_RESPONSE, "threshold_operator": "<"}
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {**_NUMERIC_RESPONSE, "threshold_operator": None}

    result = MetricSynthesizer(model=mock_model).improve(existing, "clearer wording")

    assert result["threshold_operator"] == "<"


@pytest.mark.parametrize(
    "change",
    [
        {"min_score": 5.0, "max_score": 1.0},
        {"threshold": 7.0},
    ],
)
def test_numeric_bounds_the_platform_would_reject_are_invalid(change):
    with pytest.raises(ValidationError):
        GeneratedMetric(**{**_NUMERIC_RESPONSE, **change})


def test_a_passing_category_that_is_not_a_category_is_invalid():
    with pytest.raises(ValidationError):
        GeneratedMetric(**{**_CATEGORICAL_RESPONSE, "passing_categories": ["Appropriate"]})


def test_returned_values_are_plain_strings():
    """The backend builds MetricCreate from the dict and stores it as JSON."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)

    result = MetricSynthesizer(model=mock_model).generate("numeric metric")

    assert type(result["score_type"]) is str
    assert type(result["threshold_operator"]) is str


# ── Multi-turn awareness in generation template ──────────────────


def test_generate_template_contains_multi_turn_guidance():
    """The generation template includes multi-turn evaluation guidance."""
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    rendered = synth.prompt_template.render(prompt="test")
    assert "Goal achievement" in rendered
    assert "Turn progression" in rendered
    assert "**conversation**" in rendered
    assert "**turn**" in rendered


def test_generate_template_contains_single_turn_guidance():
    """The generation template includes single-turn evaluation guidance."""
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    rendered = synth.prompt_template.render(prompt="test")
    assert "Accuracy" in rendered
    assert "Relevance" in rendered
    assert "Safety" in rendered


# ── Descriptive-field completeness ───────────────────────────────

_RICH_FIELDS = ("description", "evaluation_steps", "reasoning", "explanation")


def test_generated_metric_requires_descriptive_fields():
    """These are required so a generated metric is never threadbare."""
    for field in _RICH_FIELDS:
        assert field in GeneratedMetric.model_fields, f"{field} missing from schema"
        assert GeneratedMetric.model_fields[field].is_required(), (
            f"{field} is optional — the LLM will skip it and the metric lands with an empty field"
        )


def test_generated_metric_descriptive_fields_guide_the_llm():
    for field in _RICH_FIELDS:
        text = GeneratedMetric.model_fields[field].description or ""
        assert len(text.strip()) > 40, f"{field} needs a real description, got {text!r}"


def test_omitting_a_descriptive_field_is_a_validation_error():
    for field in _RICH_FIELDS:
        payload = {k: v for k, v in _NUMERIC_RESPONSE.items() if k != field}
        with pytest.raises(ValidationError):
            GeneratedMetric(**payload)


def test_generate_template_asks_for_descriptive_fields():
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    rendered = synth.prompt_template.render(prompt="test")
    for field in _RICH_FIELDS:
        assert field in rendered, f"generation template never mentions {field}"


def test_generate_template_asks_for_the_stored_step_format():
    """A plain '1. 2. 3.' list lands as one step in the UI, so the format is spelled out."""
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    rendered = synth.prompt_template.render(prompt="test")
    assert "Step 1:" in rendered
    assert "Step 2:" in rendered
    assert "\n---\n" in rendered


def test_step_format_reaches_the_llm_through_the_schema_too():
    """The template is only half the signal — the field description carries it as well."""
    steps = GeneratedMetric.model_fields["evaluation_steps"].description or ""
    assert "Step N:" in steps
    assert "---" in steps


def test_improve_template_asks_for_the_stored_step_format():
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    rendered = synth.improve_template.render(
        existing_metric=_NUMERIC_RESPONSE,
        prompt="make the threshold stricter",
    )
    assert "Step N:" in rendered
    assert "---" in rendered


def test_improve_template_shows_all_descriptive_fields():
    """Rule 2 says preserve unmentioned fields — impossible if unshown."""
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    rendered = synth.improve_template.render(
        existing_metric=_NUMERIC_RESPONSE,
        prompt="make the threshold stricter",
    )
    for field in _RICH_FIELDS:
        assert f"**{field}**" in rendered, f"improve template hides {field}"
    # The actual current values must be visible, not just the labels.
    assert _NUMERIC_RESPONSE["reasoning"] in rendered
    assert _NUMERIC_RESPONSE["explanation"] in rendered


# ── Improve template ─────────────────────────────────────────────


def test_improve_template_loads():
    """The improve Jinja template loads without errors."""
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    assert synth.improve_template is not None


def test_improve_template_renders_existing_metric():
    """The improve template includes existing metric fields."""
    mock_model = Mock(spec=BaseLLM)
    synth = MetricSynthesizer(model=mock_model)
    rendered = synth.improve_template.render(
        existing_metric=_NUMERIC_RESPONSE,
        prompt="make the threshold stricter",
    )
    assert "Factual Accuracy" in rendered
    assert "make the threshold stricter" in rendered


# ── improve() ────────────────────────────────────────────────────


def test_improve_returns_dict():
    """improve() returns a dict of updated metric fields."""
    mock_model = Mock(spec=BaseLLM)
    improved = dict(_NUMERIC_RESPONSE)
    improved["threshold"] = 4.0
    mock_model.generate.return_value = improved

    synth = MetricSynthesizer(model=mock_model)
    result = synth.improve(_NUMERIC_RESPONSE, "raise the threshold")

    assert isinstance(result, dict)
    assert result["threshold"] == 4.0


def test_improve_passes_schema_to_model():
    """improve() passes ImprovedMetric as the schema."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)

    synth = MetricSynthesizer(model=mock_model)
    synth.improve(_NUMERIC_RESPONSE, "any edit")

    call_kwargs = mock_model.generate.call_args
    assert call_kwargs.kwargs.get("schema") is ImprovedMetric


def test_improve_prompt_contains_existing_name_and_edit():
    """The rendered improve prompt contains the metric name and edit text."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)

    synth = MetricSynthesizer(model=mock_model)
    synth.improve(_NUMERIC_RESPONSE, "add multi-turn support")

    prompt_arg = mock_model.generate.call_args.args[0]
    assert "Factual Accuracy" in prompt_arg
    assert "add multi-turn support" in prompt_arg


def test_improve_raises_on_error_response():
    """improve() raises RuntimeError when the LLM returns an error."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {"error": "timeout"}

    synth = MetricSynthesizer(model=mock_model)

    with pytest.raises(RuntimeError, match="timeout"):
        synth.improve(_NUMERIC_RESPONSE, "anything")


# ── Targets ───────────────────────────────────────────────────────


def _report(**availability):
    return {
        "endpoint_id": "e-1",
        "since": "2026-11-23T00:00:00Z",
        "traces": 42,
        "tier": "traced",
        "kinds": [
            {
                "kind": "tool.invoke",
                "target": "tool_call",
                "spans": 42,
                "traces": 30,
                "names": [
                    {"name": "lookup_order", "count": 30},
                    {"name": "issue_refund", "count": 12},
                ],
            }
        ],
        "targets": [
            {"on": on, "availability": value, "traces": 30 if value == "seen" else 0}
            for on, value in availability.items()
        ],
    }


def test_generate_lists_every_preset_target():
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)

    MetricSynthesizer(model=mock_model).generate("refunds follow policy")

    prompt = mock_model.generate.call_args.args[0]
    for on in ("turn", "conversation", "tool_call", "retrieval", "guardrail"):
        assert f"**{on}**" in prompt
    assert "What the endpoint reports" not in prompt


def test_generate_with_a_report_lists_availability_and_names():
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        **_NUMERIC_RESPONSE,
        "target": {"on": "tool_call", "name": "issue_refund"},
    }

    result = MetricSynthesizer(model=mock_model).generate(
        "refunds follow policy", report=_report(tool_call="seen", retrieval="not_possible")
    )

    prompt = mock_model.generate.call_args.args[0]
    assert "What the endpoint reports" in prompt
    assert (
        "**tool_call**: seen, in 30 trace(s); names seen: lookup_order (30), issue_refund (12)"
        in (prompt)
    )
    assert "**retrieval**: not_possible" in prompt
    assert result["target"] == {"on": "tool_call", "name": "issue_refund"}


def test_a_report_without_targets_adds_no_section():
    """A core install's report lists no targets, so there is nothing to choose from."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)

    MetricSynthesizer(model=mock_model).generate("anything", report=_report())

    assert "What the endpoint reports" not in mock_model.generate.call_args.args[0]


def test_a_whole_trace_target_in_no_trace_gives_no_count():
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)
    report = _report(turn="seen")
    report["targets"][0]["traces"] = 0

    MetricSynthesizer(model=mock_model).generate("anything", report=report)

    prompt = mock_model.generate.call_args.args[0]
    assert "**turn**: seen\n" in prompt
    assert "in 0 trace(s)" not in prompt


def test_generated_target_takes_a_preset_and_a_name():
    target = GeneratedMetric.model_fields["target"].annotation
    assert "GeneratedTarget" in str(target)
    metric = GeneratedMetric.model_validate({**_NUMERIC_RESPONSE, "target": {"on": "retrieval"}})
    assert metric.target.on.value == "retrieval"
    assert metric.target.name is None


def test_the_schema_asks_for_every_field():
    """Gemini left optional fields out, such as max_score and the target; asked for every
    field, it answers each, with null where one doesn't apply."""
    for schema in (GeneratedMetric.model_json_schema(), ImprovedMetric.model_json_schema()):
        assert set(schema["required"]) == set(schema["properties"])


def test_an_answer_without_the_optional_fields_still_validates():
    answer = {
        key: value
        for key, value in _CATEGORICAL_RESPONSE.items()
        if key not in ("min_score", "max_score", "threshold", "threshold_operator")
    }
    assert GeneratedMetric.model_validate(answer).target is None


def test_a_step_the_endpoint_rules_out_is_still_the_one_to_propose():
    """The platform then says what to map, instead of saving a judge of something else."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = dict(_NUMERIC_RESPONSE)

    MetricSynthesizer(model=mock_model).generate(
        "refunds follow policy", report=_report(turn="seen", tool_call="not_possible")
    )

    prompt = mock_model.generate.call_args.args[0]
    assert "**tool_call**: not_possible" in prompt
    assert 'marked "not_possible", still choose it' in " ".join(prompt.split())


@pytest.mark.parametrize("fallback", ["turn", "conversation", "run"])
def test_a_step_the_endpoint_cant_report_replaces_a_coarser_target(fallback):
    """F01: the model judged "refunds follow our policy" on the conversation of an
    output-only endpoint. A refund is a tool call, so the step is proposed instead and the
    platform answers with what to map."""
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        **_NUMERIC_RESPONSE,
        "target": {"on": fallback},
        "steps": ["tool_call"],
    }

    result = MetricSynthesizer(model=mock_model).generate(
        "refunds follow policy", report=_report(turn="seen", tool_call="not_possible")
    )

    assert result["target"] == {"on": "tool_call"}
    assert "steps" not in result


def test_a_metric_comparing_with_the_test_is_not_moved_to_a_step():
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        **_NUMERIC_RESPONSE,
        "evaluation_prompt": "Did the search find {{ expected.context }}?",
        "target": {"on": "turn"},
        "steps": ["retrieval"],
    }

    result = MetricSynthesizer(model=mock_model).generate(
        "the search finds what the test expects",
        report=_report(turn="seen", retrieval="not_possible"),
    )

    assert result["target"] == {"on": "turn", "name": None}


def test_a_step_compared_with_the_test_is_sent_back_with_the_target_it_needs():
    asked = {
        **_NUMERIC_RESPONSE,
        "evaluation_prompt": "Did the search find {{ expected.context }}?",
    }
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.side_effect = [
        {**asked, "target": {"on": "retrieval"}},
        {**asked, "target": {"on": "turn"}},
    ]

    result = MetricSynthesizer(model=mock_model).generate("the search finds what is expected")

    assert 'needs target="turn"' in mock_model.generate.call_args.args[0]
    assert result["target"] == {"on": "turn", "name": None}


def test_a_step_the_endpoint_reports_keeps_the_chosen_target():
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        **_NUMERIC_RESPONSE,
        "target": {"on": "turn"},
        "steps": ["tool_call"],
    }

    result = MetricSynthesizer(model=mock_model).generate(
        "refunds follow policy", report=_report(turn="seen", tool_call="seen")
    )

    assert result["target"] == {"on": "turn", "name": None}


def test_without_a_report_the_steps_change_nothing():
    mock_model = Mock(spec=BaseLLM)
    mock_model.generate.return_value = {
        **_NUMERIC_RESPONSE,
        "target": {"on": "turn"},
        "steps": ["tool_call"],
    }

    result = MetricSynthesizer(model=mock_model).generate("refunds follow policy")

    assert result["target"] == {"on": "turn", "name": None}
    assert "steps" not in result


def test_steps_keep_only_the_kinds_of_step():
    metric = GeneratedMetric.model_validate(
        {**_NUMERIC_RESPONSE, "steps": ["turn", "retrieval", "span", "tool_call"]}
    )
    assert [step.value for step in metric.steps] == ["retrieval", "tool_call"]
