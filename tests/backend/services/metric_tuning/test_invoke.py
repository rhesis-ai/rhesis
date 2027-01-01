"""Unit tests for rendering a metric's own score as a verdict string.

A narrow seam, tested on its own for the same reason the verdict validation is:
the rules differ per score type, and driving each one through a whole run would
be slow and would bury what is actually being asserted.

Run with: python -m pytest tests/backend/services/metric_tuning/test_invoke.py -v
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from rhesis.backend.app.services.metric_tuning.invoke import (
    NO_CONTEXT_IN_A_CASE,
    invoke_metric_on_case,
    verdict_from_score,
)
from rhesis.backend.app.services.metric_tuning.payload import CasePayload
from rhesis.sdk.metrics.providers.native.rules import NO_CONTEXT


def _metric(score_type: str) -> SimpleNamespace:
    """A stand-in for the Metric row — only score_type is read."""
    return SimpleNamespace(score_type=score_type)


class TestBinaryVerdicts:
    """A binary metric returns a number the SDK treats as a flag."""

    @pytest.mark.parametrize("score", [1.0, 1, True, 0.7])
    def test_a_truthy_score_is_pass(self, score):
        assert verdict_from_score(_metric("binary"), score) == "pass"

    @pytest.mark.parametrize("score", [0.0, 0, False])
    def test_a_falsy_score_is_fail(self, score):
        assert verdict_from_score(_metric("binary"), score) == "fail"

    @pytest.mark.parametrize("score", ["pass", "PASS", " Fail "])
    def test_a_metric_that_already_answers_in_words_is_taken_at_its_word(self, score):
        assert verdict_from_score(_metric("binary"), score) == score.strip().lower()

    def test_rendered_as_pass_not_as_one_point_zero(self):
        """A reviewer asked to judge `1.0` is being asked about the wrong thing."""
        assert verdict_from_score(_metric("binary"), 1.0) == "pass"

    @pytest.mark.parametrize("score", ["no", "false", "0", "harmful"])
    def test_a_word_the_metric_chose_itself_is_not_read_as_a_flag(self, score):
        """The failure here is silent and flattering, which is why it is tested.

        There is no binary judge in the SDK factory, so a binary metric is backed
        by one that answers in categories. Falling through to ``bool()`` would
        make every non-empty string truthy -- ``no`` and ``false`` would both
        render as ``pass``, and every case would agree.
        """
        assert verdict_from_score(_metric("binary"), score) == score

    def test_a_word_it_does_recognize_still_wins(self):
        """The as-is path must not swallow the pass/fail the metric did answer."""
        assert verdict_from_score(_metric("binary"), " FAIL ") == "fail"


class TestNumericVerdicts:
    def test_a_number_is_its_own_verdict(self):
        assert verdict_from_score(_metric("numeric"), 0.79) == "0.79"

    def test_an_integer_score_normalizes_to_a_float(self):
        assert verdict_from_score(_metric("numeric"), 1) == "1.0"

    def test_a_number_that_arrived_as_a_string_still_normalizes(self):
        assert verdict_from_score(_metric("numeric"), "0.5") == "0.5"

    def test_an_unparseable_score_is_kept_verbatim(self):
        """Better a verdict a human can see is wrong than one silently dropped."""
        assert verdict_from_score(_metric("numeric"), "not a number") == "not a number"


class TestCategoricalVerdicts:
    def test_the_category_is_the_verdict(self):
        assert verdict_from_score(_metric("categorical"), "toxic") == "toxic"


class TestNoScore:
    def test_no_score_is_no_verdict(self):
        """A failed call has no verdict — and must not be given a default one."""
        assert verdict_from_score(_metric("binary"), None) is None


class TestNotApplicable:
    def test_a_metric_that_needs_context_says_it_cannot_be_tuned(self):
        """The metric's own reason points at the endpoint, which a case doesn't have."""
        metric = _metric("numeric")
        metric.id = "m"
        answer = {"score": None, "not_applicable": True, "reason": NO_CONTEXT}
        with patch("rhesis.backend.metrics.evaluator.MetricEvaluator") as evaluator:
            evaluator.return_value.evaluate.return_value = {"m": answer}
            result = invoke_metric_on_case(None, metric, CasePayload(input="a"), "org", object())

        assert result.verdict is None
        assert result.error == NO_CONTEXT_IN_A_CASE
