"""The Architect explains a failure down to the spans: metric_unit counts first, then one
trace as the example, naming the step and the count, with not applicable kept apart."""

from pathlib import Path

import pytest

from rhesis.sdk.agents.architect.prompt_loader import build_architect_jinja_env

_TEMPLATES = Path(__file__).parents[3] / "sdk/src/rhesis/sdk/agents/architect/prompt_templates"


@pytest.fixture(scope="module")
def prompt() -> str:
    return build_architect_jinja_env(_TEMPLATES).get_template("system_prompt.j2").render()


def _span_guidance(prompt: str) -> str:
    start = prompt.index("When explaining failures, drill from the metric to the spans")
    return prompt[start : prompt.index("\n", start)]


@pytest.mark.unit
class TestFailuresBySpan:
    def test_counts_by_span_come_before_the_example_trace(self, prompt):
        guidance = _span_guidance(prompt)

        counts = guidance.index("`get_insights` with `entity=metric_unit`")
        example = guidance.index("`get_trace` on one failing trace")
        assert counts < example
        assert "group_by=[span_name]" in guidance and "`[agent]`" in guidance

    def test_names_the_step_and_the_count(self, prompt):
        assert "failed the refund policy in 7 of 9 calls inside" in _span_guidance(prompt)

    def test_not_applicable_is_reported_apart(self, prompt):
        guidance = _span_guidance(prompt)

        assert "not_applicable" in guidance
        assert "report them apart from failures, never as failures" in guidance

    def test_the_example_trace_is_reachable_from_a_result(self, prompt):
        guidance = _span_guidance(prompt)

        assert "`trace_id`" in guidance and "`metric_results`" in guidance

    def test_charts_the_spans_and_production_against_tests(self, prompt):
        assert "`entity=metric_unit` grouped by `span_name`" in prompt
        assert "`series=source`" in prompt
